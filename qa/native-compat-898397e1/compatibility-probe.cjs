// Native QA entry for an isolated instance of the installed application.
const assert=require('node:assert/strict');
const {createHash}=require('node:crypto');
const {readFileSync,writeFileSync,appendFileSync,existsSync}=require('node:fs');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const {setTimeout:pause}=require('node:timers/promises');
const {app,BrowserWindow,dialog,net,session}=require('electron');

const read=file=>JSON.parse(readFileSync(file));
const spec=read(process.env.KX_QA_UPDATE_SPEC);
const home=process.env.OPEN_DEEPTUTOR_TEST_HOME;
const output=process.env.KX_QA_RECEIPT;
const stateFile=output+'.started.json';
const record=()=>read(path.join(home,'active.json'));
const events=output+'.events.jsonl';
const report=(kind,data={})=>appendFileSync(events,JSON.stringify({kind,pid:process.pid,at:Date.now(),...data})+'\n');
const originalWarning=console.warn;
console.warn=(message,...details)=>{
  if (typeof message==='string' && message.startsWith('Incremental desktop update unavailable')) {
    report('incremental-rejected',{message,detail:details.join(' ')});
  }
  originalWarning(message,...details);
};
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const memory=path.join('data','user','memory','L3','profile.md');
const allowed=new Set(spec.assets.map(row=>row.name));
const workspace=()=> {
  const file=path.join(home,'workspace-location.json');
  const name=existsSync(file)?read(file).name:'workspace';
  assert(/^(workspace|workspace-recovered-\d{13})$/.test(name));
  return path.join(home,name);
};

const original=session.fromPartition.bind(session);
const bound=new WeakSet();
function localOnly() {
  session.fromPartition=(name,...args)=>{
    const partition=original(name,...args);
    if (!/^kaixin-updates(?:-resumed-\d+)?$/.test(name)||bound.has(partition)) return partition;
    bound.add(partition);
    partition.fetch=async (input,options)=>{
      const url=new URL(input);
      const filename=path.basename(url.pathname);
      if (url.origin!=='https://kaixin-scholar-updates-1492384993.cos.ap-shanghai.myqcloud.com'
        || url.pathname!==`/desktop/${filename}` || !allowed.has(filename)) {
        report('blocked-test-route',{host:url.hostname,name:filename});
        return new Response(null,{status:404});
      }
      const response=await net.fetch(spec.origin+'/'+filename,options);
      if (!response.ok||!response.body) return response;
      const digest=createHash('sha256');
      let bytes=0;
      const body=response.body.pipeThrough(new TransformStream({
        transform(chunk,controller){digest.update(chunk);bytes+=chunk.length;controller.enqueue(chunk);},
        flush(){report('received',{name:filename,sha256:digest.digest('hex'),bytes,status:response.status});},
      }));
      return new Response(body,{status:response.status,headers:response.headers});
    };
    return partition;
  };
}
const notices=[];
dialog.showMessageBox=async (...args)=>{
  const item=args.at(-1);
  notices.push({type:item.type,message:item.message,detail:item.detail});
  if (item.buttons?.length===2 && item.detail?.includes(spec.first.runtimeId)) {
    report('confirmed',{runtime:spec.first.runtimeId});
    return {response:1};
  }
  return {response:0};
};

async function waitFor(label,predicate,limit=360000) {
  const end=Date.now()+limit;
  while (Date.now()<end) {
    const error=notices.find(notice=>notice.type==='error'||notice.type==='warning');
    if (error) throw new Error(error.message+' '+(error.detail||''));
    const result=await predicate();
    if (result) return result;
    await pause(400);
  }
  throw new Error('Timed out waiting for '+label);
}
async function viewReady() {
  return await waitFor('native learner window',async ()=>{
    for (const window of BrowserWindow.getAllWindows()) {
      const view=window.contentView.children.find(child=>child.webContents?.getURL().startsWith('http://127.0.0.1:'));
      if (view && await view.webContents.executeJavaScript('Boolean(window.kaixinDesktop?.checkForUpdates && document.body?.innerText.trim())').catch(()=>false)) return view;
    }
  });
}
async function run(){
  app.commandLine.appendSwitch('no-proxy-server');
  await app.whenReady();
  localOnly();
  report('started',{runtime:record().runtimeId});
  await import(pathToFileURL(path.join(__dirname,'src/main.mjs')));
  const view=await viewReady();
  if (!existsSync(stateFile)) {
    assert.deepEqual(record(),spec.initial);
    const originalBooks=await view.webContents.executeJavaScript(`(async()=>{
      const response=await fetch('/api/student/textbooks');
      if(!response.ok) throw Error('The baseline textbook catalogue must open');
      return (await response.json()).books.map(({id})=>id).sort();
    })()`);
    assert.deepEqual(originalBooks,spec.previous_textbook_ids);
    const initialMemory=sha(readFileSync(path.join(workspace(),memory)));
    writeFileSync(stateFile,JSON.stringify({initialMemory,pid:process.pid,textbooksBefore:originalBooks.length}));
    report('clicked-native-update');
    void view.webContents.executeJavaScript('window.kaixinDesktop.checkForUpdates()').catch(error=>{
      if(!/disposed|destroyed/i.test(error.message)) notices.push({type:'error',message:error.message});
    });
    if (spec.first.runtimeId!==spec.final.runtimeId) {
      await waitFor('committed legacy step',()=>record().signature===spec.first.signature,1200000);
      // Let the existing automatic restart run first. If the renderer guarded
      // it, follow the same visible restart control the learner receives.
      await pause(12000);
      const updatedView=await viewReady();
      if (await updatedView.webContents.executeJavaScript(`(() => {
        const button=[...document.querySelectorAll('button')].find(node =>
          node.innerText.trim()==='重新打开完成更新' && node.getClientRects().length);
        if (!button) return false;
        button.click();
        return true;
      })()`).catch(()=>false)) report('used-guarded-restart-control');
    }
  }
  await waitFor('the final signed runtime and committed upgrade journal',()=>{
    if (record().signature!==spec.final.signature) return false;
    const transaction=read(path.join(home,'upgrade.json'));
    return transaction.phase==='complete' && transaction.candidate.signature===spec.final.signature;
  },1200000);
  // A committed core can still be waiting for the separate, signed launcher.
  // Do not remove the probe or re-sign the bundle during that handoff.
  const job=path.join(home,'launcher-update.json');
  const since=Date.now();
  let asked=false,stage='';
  await waitFor('signed launcher handoff',async ()=>{
    if (!existsSync(job)) return false;
    const item=read(job);
    // After interruption recovery the signed full fallback keeps the launcher
    // installed by the verified delta. Its receipt still names that exact delta.
    if(spec.priorLauncher && item.runtime?.runtimeId===spec.priorLauncher.runtimeId){
      assert.deepEqual(item.runtime,spec.priorLauncher);
      assert.equal(item.runtime.commit,spec.final.commit);
      assert.equal(item.runtime.corePayloadSha256,spec.final.corePayloadSha256);
      assert.equal(item.buildId,spec.launcher.buildId);
      assert.equal(item.status,'current');
      assert.equal(item.restartRequired,false);
      assert.equal(read(path.join(home,'workspace-location.json')).name,path.basename(workspace()));
      report('launcher-carried');
      return true;
    }
    if(item.runtime?.runtimeId!==spec.final.runtimeId) return false;
    assert.equal(item.buildId,spec.launcher.buildId);
    if(stage!==item.status){
      stage=item.status;
      report('launcher-'+stage);
    }
    if(stage==='failed') throw Error('launcher handoff failed '+item.error);
    if(stage==='ready' && !asked && Date.now()-since>12000){
      const ready=await viewReady();
      asked=await ready.webContents.executeJavaScript(`(() => {
        const button=[...document.querySelectorAll('button')].find(node =>
          node.innerText.trim()==='重新打开完成更新' && node.getClientRects().length && !node.disabled);
        if (!button) return false;
        button.click();
        return true;
      })()`).catch(()=>false);
      if (asked) report('used-guarded-restart-control');
    }
    return stage==='current' && !item.restartRequired && item.appPid===process.pid;
  },180000);
  for(const entry of spec.launcher.files){
    assert.equal(sha(readFileSync(path.join(__dirname,entry.file))),entry.sha256,'installed launcher differs');
  }
  report('launcher-verified');
  const current=record();
  const transaction=read(path.join(home,'upgrade.json'));
  assert.deepEqual(current,spec.final);
  assert.equal(transaction.phase,'complete');
  assert.equal(transaction.previous.runtimeId,spec.first.runtimeId===spec.final.runtimeId?spec.initial.runtimeId:spec.first.runtimeId);
  const state=read(stateFile);
  assert.equal(sha(readFileSync(path.join(workspace(),memory))),state.initialMemory);
  assert.equal(sha(readFileSync(path.join(transaction.backup,memory))),state.initialMemory);
  if(spec.first.runtimeId!==spec.final.runtimeId) assert.notEqual(state.pid,process.pid);
  // A launcher can swap the renderer after the committed upgrade.
  // Only retry read-only checks when that exact frame has been disposed.
  async function queryInstalled(code) {
    for(let i=0;;i++) {
      const ready=await viewReady();
      try { return await ready.webContents.executeJavaScript(code); }
      catch(error) {
        if(i>=2 || !/Render frame was disposed|Object has been destroyed/i.test(error.message)) throw error;
        report('reacquire-installed-view',{attempt:i+1});
        await pause(1000);
      }
    }
  }
  await waitFor('a fresh check after the installed notice and cleanup',async ()=>{
    await queryInstalled('window.kaixinDesktop.checkForUpdates()');
    return notices.some(notice=>/已是最新版本|already.*up to date/i.test(notice.message));
  },90000);
  const observed=readFileSync(events,'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(observed.filter(item=>item.kind==='confirmed').length,1);
  for (const item of spec.required) {
    assert(observed.some(event=>event.kind==='received'&&event.name===item.name&&event.sha256===item.sha256&&event.bytes===item.bytes));
  }
  let textbookReplacementVerified;
  if (spec.textbook_replacement) {
    textbookReplacementVerified=await queryInstalled(`(async()=>{
      const {current,previous,page}=${JSON.stringify(spec.textbook_replacement)};
      const list=await fetch('/api/student/textbooks');
      if (!list.ok) return false;
      const {books}=await list.json();
      if (!Array.isArray(books) || !books.some(book=>book.id===current) || books.some(book=>book.id===previous)) return false;
      for(const id of [current,previous]){
        const pdf=await fetch('/api/reading/materials/'+id+'/raw',{headers:{Range:'bytes=0-4'}});
        if(pdf.status!==206){await pdf.body?.cancel();return false;}
        if(await pdf.text()!=='%PDF-') return false;
      }
      const unit=await fetch('/api/reading/materials/'+current+'/units/'+page);
      if(!unit.ok)return false;
      const value=await unit.json();
      return value.locator===page && typeof value.text==='string' && value.text.trim().length>0;
    })()`);
    assert(textbookReplacementVerified,'the new default edition and the archived original must both open');
  }
  const textbooks=await queryInstalled(`(async()=>{
    const listing=await fetch('/api/student/textbooks');
    if(!listing.ok) throw Error('The upgraded textbook catalogue must open');
    const ids=(await listing.json()).books.map(({id})=>id).sort();
    const volumes=[];
    for(const book of ${JSON.stringify(spec.bnu_textbooks)}){
      const open=await fetch('/api/student/textbooks/'+book.id+'/open',{method:'POST'});
      if(!open.ok||!(await open.json()).url.includes('/learning/reading/')) throw Error('The BNU textbook must open');
      const material='/api/reading/materials/'+book.id;
      const pdf=await fetch(material+'/raw',{headers:{Range:'bytes=0-4'}});
      if(pdf.status!==206){await pdf.body?.cancel();throw Error('The BNU textbook PDF must open');}
      if(await pdf.text()!=='%PDF-') throw Error('The BNU textbook original must be PDF');
      const unit=await fetch(material+'/units/'+book.page);
      if(!unit.ok) throw Error('The BNU textbook lesson must open');
      const value=await unit.json();
      if(value.locator!==book.page||!value.text.includes(book.text)) throw Error('The BNU textbook lesson must match the original page');
      volumes.push(book.id);
    }
    return {ids,volumes};
  })()`);
  assert.deepEqual(textbooks.ids,spec.textbook_ids);
  assert.deepEqual(textbooks.volumes,spec.bnu_textbooks.map(({id})=>id));
  const humanities=await queryInstalled(`(async()=>{
    const checked=[];
    for(const {url,sha256} of ${JSON.stringify(spec.humanities)}){
      const page=await fetch(url);
      if(!page.ok||!page.headers.get('content-type')?.includes('text/html')) throw Error('The humanities page must open');
      const hash=await crypto.subtle.digest('SHA-256',await page.arrayBuffer());
      const hex=Array.from(new Uint8Array(hash), byte=>byte.toString(16).padStart(2,'0')).join('');
      if(hex!==sha256) throw Error('The humanities page must match the frozen file');
      checked.push(url);
    }
    return checked;
  })()`);
  assert.deepEqual(humanities,spec.humanities.map(({url})=>url));
  writeFileSync(output,JSON.stringify({passed:true,batch:current.commit,from:spec.initial.runtimeId,transition:spec.first.runtimeId,
    to:current.runtimeId,nativeWindow:true,oneConfirmation:true,receiptPid:process.pid,restarted:state.pid!==process.pid,
    preservedLearningRecord:true,currentAfterRecheck:true,textbookReplacementVerified,
    textbooksBefore:state.textbooksBefore,textbooksAfter:textbooks.ids.length,bnuVolumesVerified:textbooks.volumes.length,
    humanitiesPagesVerified:humanities.length,receipt:events},null,2)+'\n');
  app.quit();
}

run().catch(error=>{
  writeFileSync(output+'.error.json',JSON.stringify({error:error.stack,notices},null,2)+'\n');
  app.exit(1);
});

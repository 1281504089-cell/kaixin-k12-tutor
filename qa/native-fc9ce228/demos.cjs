const assert = require('node:assert/strict');
const { setTimeout: delay } = require('node:timers/promises');
const { writeFileSync } = require('node:fs');
module.exports=async function demos(contents,waitFor,output,commit){
  const result={commit,tests:[]};
  const origin=new URL('/',contents.getURL());
  const run=snippet=>contents.executeJavaScript(snippet);
  const ready=(name,fn)=>waitFor(name,fn,35000);
  const visible='[...document.querySelectorAll(\'iframe[src*="math-models"]\')].filter(x=>x.checkVisibility({visibilityProperty:true,opacityProperty:true}) && !x.closest(\'[aria-hidden=true]\') && x.getBoundingClientRect().left<innerWidth)';
  for(const [code,point] of [['H023','P'],['G004','E']]){
    const row={code};
    const url=new URL('/chat/qa-history-'+code.toLowerCase(),origin).href;
    const link='[data-inline-experiment] a[href="#dt-experiment-math-model-'+code.toLowerCase()+'"]';
    for (const pass of ['first','reopened']){
      await contents.loadURL(url);
      await ready('saved '+code,()=>run("document.querySelector("+JSON.stringify(link)+")?.getClientRects().length"));
      await run("document.querySelector("+JSON.stringify(link)+").scrollIntoView({block:'center',behavior:'instant'})");
      await delay(900);
      const t=Date.now();
      await run("document.querySelector("+JSON.stringify(link)+").click()");
      const model=await ready('local model '+code,()=>contents.mainFrame.framesInSubtree.find(f=>f.url.includes('/math-models/'+code+'/index.html')));
      assert.equal(new URL(model.url).origin,origin.origin);
      await ready('one visible model',()=>run(visible+'.length===1'));
      const inside=expr=>model.executeJavaScript(expr);
      const target=JSON.stringify('#labSvg [data-name="'+point+'"]');
      await ready('point '+point,()=>inside('document.querySelector('+target+')?.getClientRects().length'));
      await ready('interactive display loaded',()=>run(visible+"[0]?.hasAttribute('inert')===false"));
      await inside("document.fonts.ready.then(()=>true)");
      await inside("Promise.all(document.getAnimations().filter(a=>a.playState==='running'&&Number.isFinite(a.effect?.getComputedTiming().endTime)).map(a=>a.finished.catch(()=>null))).then(()=>true)");
      await delay(850);
      await inside("document.querySelector('#labSvg').scrollIntoView({block:'center',behavior:'instant'})");
      await delay(500);
      const read=()=>inside(`(()=>{
        const result=Object.fromEntries(['vP','vXY','vRect','vTri','vAEC','vAFC','caseTag','proofLab'].map(k=>[k,document.getElementById(k)?.textContent]).filter(x=>x[1]));
        if(result.vAEC){
          const {AEC,AFC,isInside}=lab.angles();
          result.raw={AEC,AFC,isInside};
        }
        return result;
      })()`);
      const initial=await read();
      row[pass]={ms:Date.now()-t,initial,src:new URL(model.url).pathname};
      if(pass==='first'){
        let before='';
        await ready('point stationary',async()=>{
          const pos=await inside("(()=>{const m=document.querySelector("+target+").getScreenCTM();return [m.e,m.f,m.a,m.d].join(',')})()");
          const stable=pos===before;
          before=pos;
          return stable;
        });
        const box=await run('(()=>{ const q='+visible+'[0],r=q.getBoundingClientRect(); return [r.x+q.clientLeft,r.y+q.clientTop] })()');
        const [x,y,dx,dy]=await inside("(()=>{const m=document.querySelector("+target+").getScreenCTM();return [m.e,m.f,m.a*"+(point==='P'?90:65)+",m.d*"+(point==='P'?0:-22)+"]})()");
        const pointAt=await inside("document.elementFromPoint("+x+","+y+")?.getAttribute('data-name')");
        console.log('pointer target',pointAt,box,x,y,contents.getZoomFactor());
        assert.equal(pointAt,point);
        assert(await run(visible+'[0]===document.elementFromPoint('+(box[0]+x)+','+(box[1]+y)+')'));
        contents.focus();
        await inside("document.querySelector('#labSvg').addEventListener('pointerdown',e=>window.__qaPoint=e.target.dataset.name,{capture:true,once:true})");
        writeFileSync(output+'.'+code+'.before.png',(await contents.capturePage()).toPNG());
        const bridge=contents.debugger;
        bridge.attach('1.3');
        try {
          const move=(type,n)=>bridge.sendCommand('Input.dispatchMouseEvent',{
            type,x:box[0]+x+dx*n,y:box[1]+y+dy*n,button:type==='mouseMoved'&&!n?'none':'left',buttons:type==='mouseReleased'||(type==='mouseMoved'&&!n)?0:1,clickCount:type==='mouseMoved'?0:1
          });
          await move('mouseMoved',0);await move('mousePressed',0);
          for(let i=1;i<=10;i++){await move('mouseMoved',i/10);await delay(35)}
          await move('mouseReleased',1);
        } finally {bridge.detach()}
        await delay(500);
        const after=await read();
        row.drag=after;row.pointerHit=await inside('window.__qaPoint');
        writeFileSync(output+'.'+code+'.json',JSON.stringify({row,box,x,y,dx,dy}));
        assert.equal(row.pointerHit,point);
        if(point==='P'){
          assert(initial.vP && after.vP && after.vRect && after.vTri);
          assert(initial.vXY.includes(' = '));
          const values=after.vXY.match(/[0-9]+(?:[.][0-9]+)?/g).map(Number);
          assert.equal(values.length,3);
          assert.equal(after.vXY.includes(' ≈ '),Math.abs(values[0]*values[1]-values[2])>1e-7);
          assert.notEqual(initial.vP,after.vP);
          assert.equal(initial.vRect,after.vRect); assert.equal(initial.vTri,after.vTri);
          assert.equal(parseFloat(after.vRect),2*parseFloat(after.vTri));
        } else {
          assert.notEqual(initial.vAEC,after.vAEC);
          for(const state of [initial,after]){
            const {AEC,AFC,isInside}=state.raw;
            assert(isInside && Math.abs(AEC-2*AFC)<1e-6);
            assert.equal(parseFloat(state.vAEC),Math.round(AEC));
            assert.equal(parseFloat(state.vAFC),Math.round(AFC));
            if(Math.round(AEC)!==2*Math.round(AFC)){
              assert(state.caseTag.includes("∠AEC = 2∠AFC") && state.caseTag.includes("取整"));
              assert(!state.caseTag.includes("° = 2 × "));
            }
            assert(state.proofLab.includes("∠AFC = α + β ≈ "));
          }
        }
        writeFileSync(output+'.'+code+'.png',(await contents.capturePage()).toPNG());
        await inside("document.getElementById('btnReset').click()");
        await delay(550); row.reset=await read();assert.deepEqual(row.reset,initial);
      } else assert.deepEqual(initial,row.first.initial);
      await ready('close preview',()=>run(`(()=>{const el=[...document.querySelectorAll('button')].find(e=>['关闭互动实验','关闭查看器'].includes(e.getAttribute('aria-label')||e.innerText.trim())&&e.getClientRects().length);if(!el)return false;el.click();return true})()`));
      await ready('preview exited',()=>run(visible+'.length===0'));
      await delay(650);
      assert(await run(`[...document.querySelectorAll('iframe[src*="math-models"]')].every(x=>!x.checkVisibility({visibilityProperty:true,opacityProperty:true}) || x.getBoundingClientRect().left>=innerWidth-1 || x.getBoundingClientRect().right<=1)`));
      assert(await run('document.querySelector('+JSON.stringify(link)+')?.getClientRects().length'));
    }
    result.tests.push(row);
  }
  result.passed=true;
  writeFileSync(output+'.demos.json',JSON.stringify(result,null,2)+'\n');
  return result;
}

const {chromium}=require('playwright-core'),fs=require('node:fs'),path=require('node:path');
const question="请你根据旋转缩放帮我出 3 道选择题测试一下，不查资料，自己出题。每道题旁边必须给我配一个图。";
(async()=>{const b=await chromium.connectOverCDP('http://127.0.0.1:'+process.env.QA_CDP);
const label=(process.env.QA_TRIAL||'')+process.argv[2],record={question, cards:[], submitted:false};let page,start;
try{
 for(let i=0;i<160&&!page;i++){
   page=b.contexts()[0].pages().find(p=>p.url().startsWith('http://127.0.0.1:'));
   if(!page)await new Promise(r=>setTimeout(r,750));
 }
 if(!page)throw Error('隔离桌面未打开聊天窗口');
 await page.bringToFront();
 await page.setViewportSize({width:1360,height:920});
 const nav=page.locator('button.dt-navigation-toggle').filter({hasText:'科目项目'});
 await nav.waitFor({timeout:50000});
 if(await nav.getAttribute('aria-expanded')==='false')await nav.click();
 const created=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().includes('/student-study/math/conversations'),{timeout:55000});
 await page.getByRole('button',{name:'在数学中新建对话',exact:true}).click({timeout:50000});
 const {session_id}=await (await created).json();
 await page.waitForURL(u=>u.pathname==='/chat/'+session_id,{waitUntil:'commit',timeout:70000});
 await page.waitForFunction(()=>document.querySelector('button[aria-label="选老师"]')?.innerText.includes('数学')&&!document.querySelector('[data-chat-message-role="user"]'),null,{timeout:60000});
 fs.writeFileSync(path.join(__dirname,'../native-9719ddda/case'),process.env.QA_CASE_ID||'quiz');
 await page.locator('textarea:visible').last().fill(question);
 start=performance.now();
 await page.getByRole('button',{name:'发送',exact:true}).click();
 await page.locator('[data-chat-message-role="user"]').filter({hasText:question}).waitFor({state:'visible',timeout:25000});
 record.studentTurnVisible=true;
const msg=page.locator('[data-chat-message-role=assistant]').last(), figures=msg.locator('section[aria-label="本题配图"]').filter({has:page.locator('[id^="teaching-figure-exercise-"]')});
let last=null;
for(let i=0;i<3;i++){
 let limit=i?7000:(['once','always'].includes(process.env.QA_CASE_ID)?45000:100000);
 await Promise.race([figures.last().waitFor({timeout:limit}),msg.getByText(/这道题的配图没有通过核对|请求的操作未完成/).first().waitFor({timeout:limit}).then(()=>{throw Error('本轮配图或题卡未交付')})]);
 const figure=figures.last();await figure.scrollIntoViewIfNeeded();const svg=figure.locator('svg[viewBox],canvas[data-board-ready=true],img');
 await svg.first().waitFor({timeout:limit});const opt=msg.locator('button[aria-pressed]:enabled').filter({hasNotText:'自己填写'});await Promise.race([opt.first().waitFor({timeout:limit}),msg.getByText(/这道题的配图没有通过核对|请求的操作未完成/).first().waitFor({timeout:limit}).then(()=>{throw Error('未交付可答题卡')})]);
 const expected=(process.env.QA_CASE_ID==='always'?[1,3]:[1,2,3])[i];
 // The signed web app loads formatted question math only after the card is mounted.
 await page.waitForFunction(({number})=>{
   const sections=[...document.querySelectorAll('section[aria-label="本题配图"]')];
   const origin=sections.findLast(el=>el.querySelector('[id^="teaching-figure-exercise-"]')&&el.getClientRects().length)?.parentElement;
   const stem=origin?.previousElementSibling?.innerText.trim();
   const labels=[...origin?.nextElementSibling?.querySelectorAll('button[aria-pressed] > span:nth-child(2)')||[]];
   return stem?.startsWith('第'+number+'题') && labels.length===4 && labels.every(label=>label.innerText.trim());
 },{number:expected},{timeout:25000});
 const card=await figure.evaluate(el=>({
   stem:el.parentElement.previousElementSibling?.innerText,
   options:[...el.parentElement.nextElementSibling?.querySelectorAll('button[aria-pressed]')||[]].map(b=>b.innerText),
   caption:el.querySelector('figcaption')?.innerText,
   svg:el.querySelector('svg[viewBox]')?.outerHTML.slice(0,24000),
   canvas:!!el.querySelector('canvas[data-board-ready=true]')
 }));
 if (last===card.stem) throw Error('题卡未切换');last=card.stem;record.cards.push({...card,ms:Math.round(performance.now()-start)});
 await figure.screenshot({path:path.join(process.cwd(),label+'-q'+(i+1)+'.png')});const wasLast=await msg.getByRole('button',{name:/^提交(回答)?$/}).count();await opt.first().click();
 if(wasLast)break;
 await page.waitForTimeout(150);
}
if (process.env.QA_CASE_ID==='always') {
  const notice=msg.getByText(/暂缺配图的题号[：:]\s*2/);
  await notice.first().waitFor({state:'visible',timeout:15000});
  record.deliveryNotice=await notice.first().innerText();
}
const submit=msg.getByRole('button',{name:/^提交(回答)?$/});if(await submit.count()){await submit.click();await page.getByTestId('ask-user-answers').last().waitFor({timeout:18000});record.submitted=true;await msg.locator('button[aria-pressed]:enabled').first().waitFor({state:'hidden',timeout:12000}).catch(()=>{});await page.waitForTimeout(1000);}
}catch(e){record.error=String(e).slice(0,420);}finally{if(page){record.final=(await page.locator('[data-chat-message-role=assistant]').last().innerText().catch(()=>'' )).slice(-4600);}record.endMs=start?Math.round(performance.now()-start):null;fs.writeFileSync(path.join(process.cwd(),label+'-quiz.json'),JSON.stringify(record,null,2));console.log(label,record.cards.map(c=>c.ms),record.submitted,record.error?record.final.slice(-700):'');await b.close();}})().catch(e=>{console.error(e);process.exitCode=1});

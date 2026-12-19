const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');

const mode = process.env.QA_CASE_ID;
const mixed = mode === 'fraction-mixed';
const shouldContinue = mode === 'fraction-all';
const question = mode === 'fraction-no-agreement' ?
  '照刚讲的同分母分数加减，最后答案留给我自己填。你自己编四个小空，不用查资料。' :
  '用四道题让我验收同分母分数加减。四道题由你原创，不用查资料。第八单元按教材顺序，只有这组都做对才直接讲下一个知识点。';
const receipt = { mode, question, passed: false };

(async () => {
  const browser = await chromium.connectOverCDP('http://127.0.0.1:' + process.env.QA_CDP);
  const page = browser.contexts()[0].pages().find(tab => tab.url().startsWith('http://127.0.0.1:'));
  try {
    assert(page);
    await page.bringToFront();
    await page.setViewportSize(mixed ? { width: 820, height: 1080 } : { width: 1360, height: 920 });
    const nav = page.locator('button.dt-navigation-toggle').filter({ hasText: '科目项目' });
    await nav.waitFor({ timeout: 30000 });
    if (await nav.getAttribute('aria-expanded') === 'false') await nav.click();
    const created = page.waitForResponse(response => response.request().method() === 'POST' &&
      response.url().includes('/student-study/math/conversations'), { timeout: 45000 });
    await page.getByRole('button', { name: '在数学中新建对话', exact: true }).click();
    const { session_id: session } = await (await created).json();
    await page.waitForURL(url => url.pathname === '/chat/' + session, { waitUntil: 'commit', timeout: 60000 });
    await page.waitForFunction(() => document.querySelector('button[aria-label="选老师"]')?.innerText.includes('数学') &&
      !document.querySelector('[data-chat-message-role="user"]'), null, { timeout: 45000 });
    fs.writeFileSync(path.join(__dirname, '../native-9719ddda/case'), mode, 'utf8');

    // Wait for the new chat's selected model so the toolbar has finished switching.
    await page.waitForFunction(() => {
      const box=document.querySelector('.dt-composer-surface');
      return box && /DeepSeek/i.test(box.innerText) && !box.innerText.includes('模型加载中') &&
        box.querySelector('button[aria-label="录制语音"]') && box.querySelector('button[aria-label="发送"]');
    }, null, { timeout: 12000 });
    await page.locator('textarea:visible').last().fill(question);
    // A new session changes the toolbar width. Only click once, with a stable hit target.
    await page.evaluate(() => {
      const button=()=>document.querySelector('.dt-composer-surface button[aria-label="发送"]');
      const tip=()=>{
        const btn=button();
        if(!btn)return null;
        const r=btn.getBoundingClientRect();
        const area=btn.closest('.dt-composer-surface')?.getBoundingClientRect();
        return [r.x,r.y,r.width,r.height,area?.x,area?.width,btn.disabled];
      };
      const trace = e => {
        const target=e.target.closest('button');
        console.log('QA-press',e.type,target?.getAttribute('aria-label')||e.target.tagName,e.clientX,e.clientY,JSON.stringify(tip()));
        if(e.type==='click')for(const n of ['pointerdown','pointerup','click'])document.removeEventListener(n,trace,true);
      };
      for(const n of ['pointerdown','pointerup','click'])document.addEventListener(n,trace,true);
      let prev, since;
      window.__qaReady=()=>{
        const pos=tip();
        if(!pos || pos[6]){prev=null;return false}
        const key=JSON.stringify(pos);
        if(prev!==key){
          prev=key;since=performance.now();
          console.log('QA-press position',key);
          return false;
        }
        return performance.now()-since>=250 &&
          document.elementFromPoint(pos[0]+pos[2]/2,pos[1]+pos[3]/2)?.closest('button')===button();
      };
    });
    page.on('console',m=>{if(m.text().startsWith('QA-press '))console.log(m.text())});
    await page.waitForFunction(()=>window.__qaReady(), null, { timeout: 12000 });
    await page.getByRole('button', { name: '发送', exact: true }).click();
    const assistant = page.locator('[data-chat-message-role="assistant"]');
    const card = assistant.first();
    const next = card.getByRole('button', { name: '下一题', exact: true });
    const tabs = card.locator('button').filter({ has: page.locator('span.truncate') });
    const navMath = tabs.locator('.mfrac');
    await next.waitFor({ timeout: 75000 });
    await navMath.first().waitFor({ timeout: 20000 });
    assert(await navMath.count() >= 4);
    assert.equal(await assistant.getByText('答案表', { exact: true }).count(), 0);
    const answers = card.locator('button[aria-pressed]:visible:enabled');
    await answers.first().click();
    await tabs.nth(1).click();
    const freeText = card.locator('textarea:visible');
    await freeText.waitFor({ timeout: 20000 });
    await card.getByText('（直接在框里写分数）', { exact: false }).last().waitFor({ timeout: 18000 });
    await card.locator('div.font-medium > .katex .mfrac').first().waitFor({ timeout: 18000 });
    if (mixed) {
      await card.getByRole('button', { name: '跳过', exact: true }).click();
    } else {
      await freeText.fill('3/8');
    }
    await tabs.nth(2).click();
    await answers.nth(mixed ? 1 : 0).click();
    await tabs.nth(3).click();
    await answers.first().click();
    await tabs.nth(3).click();
    const submittedAt = performance.now();
    await card.getByRole('button', { name: '提交回答', exact: true }).click({ timeout: 8000 });
    const submitted = page.locator('[data-chat-message-role="user"]').last().locator('[data-chat-message-text]');
    await submitted.locator('.mfrac').first().waitFor({ timeout: 20000 });
    assert.equal(await submitted.locator('.mfrac').count(), 3);
    assert((await submitted.innerText()).includes(mixed ? '未作答' : '3/8'));
    const response = assistant.last();
    const table = response.locator('table');
    const remaining=()=>Math.max(1,75000-Math.ceil(performance.now()-submittedAt));
    await table.waitFor({ state: 'visible', timeout: remaining() });
    receipt.answer_table_ms = Math.round(performance.now() - submittedAt);
    const rows = table.locator('tbody tr');
    receipt.rows_at_first_paint=await rows.count();
    // Streaming Markdown mounts the table before the final row and explanation.
    await rows.nth(3).waitFor({state:'visible',timeout:remaining()});
    await response.getByText('解析',{exact:false}).first().waitFor({state:'visible',timeout:remaining()});
    await page.getByRole('button',{name:'发送',exact:true}).waitFor({state:'visible',timeout:remaining()});
    receipt.rendered_ms = Math.round(performance.now() - submittedAt);
    assert.equal(await rows.count(), 4);
    assert.deepEqual(await table.locator('th').allTextContents(), ['题号', '你的作答', '正确答案', '结果']);
    assert.deepEqual(await rows.locator('td:last-child').allTextContents(), mixed ?
      ['正确', '未作答', '错误', '正确'] : ['正确', '正确', '正确', '正确']);
    const body = await response.innerText();
    assert(body.indexOf('答案表') < body.indexOf('解析'));
    const continuation = await response.getByText('下一个知识点', { exact: true }).count();
    assert.equal(continuation, Number(shouldContinue));
    assert(!body.includes('"grades"'));
    if (shouldContinue) assert(body.indexOf('解析') < body.indexOf('下一个知识点'));
    await table.screenshot({ path: mode + '-answer-table.png' });
    await page.reload();
    await page.locator('[data-chat-message-role="assistant"]').last().locator('table').waitFor({ timeout: 65000 });
    const saved = page.locator('[data-chat-message-role="user"]').last().locator('[data-chat-message-text]');
    await saved.locator('.mfrac').first().waitFor({ timeout: 18000 });
    assert.equal(await saved.locator('.mfrac').count(), 3);
    receipt.historyReopened = true;
    receipt.answerTableFirst = true;
    receipt.continued = Boolean(continuation);
    receipt.passed = true;
  } catch (error) {
    receipt.error = String(error);
    if (page) receipt.visible = (await page.locator('[data-chat-message-role]').allTextContents()).join('\n').slice(-3000);
    throw error;
  } finally {
    fs.writeFileSync(mode + '-result.json', JSON.stringify(receipt, null, 2));
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

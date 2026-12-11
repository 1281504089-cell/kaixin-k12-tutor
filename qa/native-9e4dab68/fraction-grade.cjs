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

    await page.locator('textarea:visible').last().fill(question);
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
    await table.waitFor({ state: 'visible', timeout: 75000 });
    receipt.answer_table_ms = Math.round(performance.now() - submittedAt);
    const rows = table.locator('tbody tr');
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

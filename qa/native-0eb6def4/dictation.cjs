const assert = require("node:assert/strict");
const { chromium } = require('playwright-core');
const path = require("node:path");
const fs = require("node:fs/promises");

(async () => {
  const browser = await chromium.connectOverCDP("http://127.0.0.1:"+process.env.QA_CDP);
  try {
    const page = browser.contexts()[0].pages().find(tab => tab.url().startsWith("http://127.0.0.1:"));
    assert(page);
    await page.bringToFront();
    const wave = await fs.readFile(path.join(__dirname, "../native-9719ddda/测试口令.wav"));
    await page.addInitScript(base64 => {
      const fetch = window.fetch.bind(window);
      window.fetch = async (resource, init) => {
        if (String(resource).includes("/api/voice/stt?") && init?.body instanceof FormData) {
          const file = init.body.get("file");
          const view = new DataView(await file.arrayBuffer());
          window.__qaVoice = {name:file.name, type:file.type,
            channels:view.getUint16(22,true), sampleRate:view.getUint32(24,true)};
        }
        return fetch(resource, init);
      };
      const record = MediaRecorder.prototype.start;
      MediaRecorder.prototype.start = function(...args) {
        const value = record.apply(this, args);
        if (window.__qaAudio) {
          const {source,audio} = window.__qaAudio;
          source.start(audio.currentTime + 0.22);
        }
        return value;
      };
      navigator.mediaDevices.getUserMedia = async () => {
        window.__qaMicRequested = true;
        const audio = new AudioContext();
        const source = audio.createBufferSource();
        const bytes = Uint8Array.from(atob(base64), char => char.charCodeAt(0)).buffer;
        source.buffer = await audio.decodeAudioData(bytes);
        const capture = audio.createMediaStreamDestination();
        source.connect(capture);
        await audio.resume();
        window.__qaAudio = {source,audio,capture};
        source.onended = () => { window.__qaAudio.endedAt = audio.currentTime; };
        window.__qaMicReady = [audio.state];
        return capture.stream;
      };
    },wave.toString("base64"));
    await page.goto(new URL("/chat?dt_workspace=", page.url()).href, { waitUntil: "domcontentloaded" });
    const input = page.locator("textarea:visible").last();
    await input.waitFor({timeout: 12000});
    await page.waitForLoadState("load");
    await page.getByRole("button", {name:"选老师",exact:true}).last().waitFor({timeout:30000});
    const viewer = page.locator('.dt-viewer-panel[data-open="true"]');
    if (await viewer.count()) {
      await viewer.getByRole('button',{name:'关闭查看器',exact:true}).click();
      await viewer.waitFor({state:'hidden',timeout:15000});
    }
    await input.fill("录音验收");
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(button => (button.getAttribute('aria-label') === '发送' || button.title === '发送') && !button.disabled), null, {timeout:12000});
    await input.fill("");
    await page.waitForLoadState("networkidle", {timeout:7000}).catch(() => {});

    const origin = page.getByRole("button", {name:"录制语音",exact:true}).last();
    await origin.waitFor({timeout:12000});
    await origin.click();
    const stop = page.getByRole("button", {name:/完成录音|结束录音|停止录音/}).last();
    try {
      await stop.waitFor({timeout:20000});
    } catch (error) {
      const state = await page.evaluate(() => ({micRequested:!!window.__qaMicRequested,device:window.__qaMicReady, alerts:[...document.querySelectorAll('[role="alert"],[role="status"]')].map(el=>el.innerText), buttons:[...document.querySelectorAll('button[aria-label*=录]')].map(el=>el.getAttribute("aria-label"))}));
      throw Error("Recording did not start: "+JSON.stringify(state), {cause:error});
    }
    await page.waitForFunction(() => {
      const capture = window.__qaAudio;
      return Number.isFinite(capture?.endedAt) && capture.audio.currentTime - capture.endedAt >= 0.4;
    }, null, {timeout:20000});
    const response = page.waitForResponse(res => res.url().includes("/api/voice/stt?local=true") && res.request().method()==="POST", {timeout:30000});
    const started = performance.now();
    await stop.click();
    const upload = await response;
    const backend = await upload.json();
    assert(upload.ok(), JSON.stringify(backend));
    console.log("Isolated offline transcription", JSON.stringify(backend));
    const format = await page.evaluate(() => window.__qaVoice);
    assert.deepEqual(format, { name: "recording.wav", type: "audio/wav", channels: 1, sampleRate: 16000 });
    await page.waitForFunction(() => [...document.querySelectorAll("textarea")].some(el => el.value.includes("旋转")), {timeout:12000});
    const text = await input.inputValue();
    assert(/^请给我(?:三道|3道|三兆)旋转练习题?[。.]?$/.test(text.trim()), text);
    assert.equal(text, backend.text);
    const corrected = text.replace("三兆", "三道").replace(/练习([。.]?)$/, "练习题$1");
    if (corrected !== text) {
      await input.fill(corrected);
    }
    assert.equal(await input.inputValue(), corrected);
    assert(/^请给我(?:三道|3道)旋转练习题[。.]?$/.test(corrected.trim()), corrected);
    const receipt = { desktopRecordingToInputMs: Math.round(performance.now() - started), format, finishedFixturePlayback: true, offlineTranscript: text, studentCorrectedTranscript: corrected };
    await fs.writeFile(path.join(process.cwd(), "native-dictation.json"), JSON.stringify(receipt, null, 2) + "\n");
    console.log(JSON.stringify(receipt));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

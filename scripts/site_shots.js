// 합성 데이터(sample_output/)로 홈페이지를 만들어 README 용 화면을 찍는다 → docs/img/regradar-*.png
// 문서 생성용 개발 도구다. 런타임(radar/)은 이 스크립트와 Playwright 에 의존하지 않는다. 실제 기관 공지는 쓰지 않는다.
// 실행: python -m radar.site --reports sample_output --out reports/shots/index.html && node scripts/site_shots.js
//       (Playwright 필요. 설치된 Chrome 을 쓰려면 PW_CHANNEL=chrome)
const path = require('path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const page = 'file://' + path.join(root, 'reports/shots/index.html');
const out = (name) => path.join(root, 'docs/img', name);

(async () => {
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });
  const open = async (width, height) => {
    const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: 'light', deviceScaleFactor: 2 });
    await ctx.clock.install({ time: new Date('2026-11-24T03:00:00Z') });   // 합성 데이터의 실행일. "n일 전 확인" 이 찍을 때마다 달라지지 않게
    const p = await ctx.newPage();
    await p.goto(page); await p.waitForTimeout(600);
    return p;
  };
  let p = await open(1280, 800);
  await p.screenshot({ path: out('regradar-home.png') });
  await p.locator('#list .card .open').first().click(); await p.waitForTimeout(400);
  await p.screenshot({ path: out('regradar-detail.png') });
  await p.keyboard.press('Escape');
  for (const n of [0, 1, 3]) await p.locator('#list .card .star').nth(n).click();
  await p.goto(page + '#brief'); await p.clock.runFor(5000); await p.waitForTimeout(400);   // 알림 글이 사라진 뒤에 찍는다
  await p.screenshot({ path: out('regradar-brief.png') });
  p = await open(390, 800);
  await p.screenshot({ path: out('regradar-phone.png') });
  await browser.close();
  console.log('wrote docs/img/regradar-{home,detail,brief,phone}.png');
})();

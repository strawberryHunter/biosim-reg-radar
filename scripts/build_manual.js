// docs/manual/manual.html → docs/MANUAL.pdf (+ 다이제스트 스크린샷 docs/manual/digest.png)
// 문서 생성용 개발 도구다. 런타임(radar/)은 이 스크립트와 Playwright 에 의존하지 않는다.
// 실행: node scripts/build_manual.js   (Playwright + Chromium 필요. 설치된 Chrome 을 쓰려면 PW_CHANNEL=chrome)
const path = require('path');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '..');
const url = (p) => 'file://' + path.join(root, p);

(async () => {
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });   // 설치된 Chrome 을 쓰려면 PW_CHANNEL=chrome
  // 1) 합성 데이터 HTML 다이제스트 윗부분을 캡처한다 (실제 기관 공지는 쓰지 않는다)
  const shot = await browser.newPage({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2 });
  await shot.goto(url('sample_output/digest_2026-11-24.html'));
  await shot.screenshot({ path: path.join(root, 'docs/manual/digest.png'), clip: { x: 0, y: 0, width: 1100, height: 620 } });
  // 2) 매뉴얼 HTML 을 A4 PDF 로 찍는다
  const page = await browser.newPage();
  await page.goto(url('docs/manual/manual.html'), { waitUntil: 'load' });
  await page.pdf({
    path: path.join(root, 'docs/MANUAL.pdf'), format: 'A4', printBackground: true, preferCSSPageSize: true,
    displayHeaderFooter: true, headerTemplate: '<span></span>',
    footerTemplate: '<div style="font-family:Noto Sans CJK KR,Apple SD Gothic Neo,Arial,sans-serif;font-size:8px;color:#888;width:100%;text-align:center;">Biosim Reg Radar 사용 매뉴얼 · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',
  });
  await browser.close();
  console.log('wrote docs/MANUAL.pdf');
})();

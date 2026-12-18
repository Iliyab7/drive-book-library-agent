import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);
const root = path.resolve(import.meta.dirname, '..');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE ||
  require.resolve('playwright', {paths:[path.join(root,'runtime/browser'), root]}));

export function browserPath() {
  const explicit = process.env.CHROMIUM_EXECUTABLE_PATH || process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
  if (explicit) {
    fs.accessSync(explicit, fs.constants.X_OK);
    if (!fs.statSync(explicit).isFile()) throw Error('Expected Chromium executable');
    return path.resolve(explicit);
  }
  const names = ['chromium','chromium-browser','google-chrome','google-chrome-stable','chrome.exe','msedge.exe'];
  const candidates = [chromium.executablePath(),
    ...process.env.PATH.split(path.delimiter).filter(Boolean).flatMap(dir => names.map(name => path.join(dir,name))),
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    ...[process.env.PROGRAMFILES, process.env.LOCALAPPDATA].filter(Boolean).map(dir => path.join(dir,'Google/Chrome/Application/chrome.exe'))];
  return candidates.find(p => {
    try { fs.accessSync(p,fs.constants.X_OK); return fs.statSync(p).isFile(); }
    catch { return false; }
  });
}
export const launch = () => chromium.launch({headless:true, executablePath:browserPath()});
if (process.argv[1] === import.meta.filename) {
  console.log(JSON.stringify({executable:browserPath(),version:require(process.env.PLAYWRIGHT_MODULE ?
    path.join(path.dirname(require.resolve(process.env.PLAYWRIGHT_MODULE)), 'package.json') :
    require.resolve('playwright/package.json',{paths:[path.join(root,'runtime/browser'),root]})).version}));
  if (process.argv[2]) {
    const browser = await launch();
    try {
      const page = await browser.newPage();
      await page.route('**/*', route => route.abort());
      const font = fs.readFileSync(path.join(root,'assets/fonts/Vazirmatn-Regular.ttf')).toString('base64');
      await page.setContent(`<style>@font-face{font-family:V;src:url(data:font/ttf;base64,${font})}body{font-family:V}</style><p dir="rtl">آزمون چاپ فارسی ۱۲۳</p>`);
      if (!await page.evaluate(async () => (await document.fonts.load('16px V')).length)) throw Error('Missing font');
      await page.pdf({path:process.argv[2],format:'A4'});
    } finally { await browser.close(); }
  }
}

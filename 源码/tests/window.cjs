
const {chromium}=require("playwright"),fs=require("fs"),path=require("path"),url=require("url"),assert=require('node:assert/strict');
const file=fs.readFileSync(path.join(process.argv[2],'工作台地址.txt'),'utf8')+'/';
async function run(test){
 const opts={headless:true,args:['--disable-background-networking','--disable-extensions','--no-default-browser-check','--no-first-run']};
 if(!fs.existsSync(chromium.executablePath()))opts.executablePath='C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
 const browser=await chromium.launch(opts);
 try{
 const page=await browser.newPage({viewport:{width:1440,height:900},offline:false});const errors=[],rqs=[];page.on('pageerror',e=>{errors.push(String(e));console.log(String(e))});page.on('request',r=>{if(!r.url().startsWith(file))rqs.push(r.url())});
 page.setDefaultTimeout(5000);
 const click=async id=>page.locator(`[data-do="${id}"]`).first().click(),get=async(selector='body')=>page.locator(selector).first().innerText(),size=async(width,height)=>page.setViewportSize({width,height}),shot=async(name,full=false)=>{await page.screenshot({path:`验证/1.0.3/${name}.png`,fullPage:full})};
 const check=async (sel,t)=>assert.ok((await get(sel)).includes(t),sel+' expected '+t+' actual '+(await get(sel)).slice(0,260));
 const wait=()=>page.waitForTimeout(820);
 await page.goto(file);await wait();assert.deepEqual(errors,[]);await test({page,click,get,size,shot,check,wait});assert.deepEqual(errors,[]);assert.deepEqual(rqs,[]);console.log('No external requests or JS errors');
 }finally{await browser.close()}
}


run(async({page,click,get,size,shot,check,wait})=>{
 console.log((await get()).slice(0,420));
 const expect=async phrase=>await page.getByText(phrase,{exact:false}).first().waitFor({state:'visible'});
 await check('body','1,600');await check('body','5.71');await shot('01-工作台',true);
 await click('trigger');await expect('模拟 · 写应答');await click('logs');await expect('16000');
 await check('body','4006');await shot('02-通信明细',true);
 const download=page.waitForEvent('download');await click('csv');const dl=await download;await dl.saveAs(path.resolve('验证/1.0.3/工作台模拟读写.csv'));
 await click('settings');await shot('03-离线设备通信',true);await click('plcTab');await shot('03-Modbus寄存器',true);await page.keyboard.press('F2');
 await expect('人工接管中');await click('control');await click('home');await click('pick-C');await expect('人工决定 · C');await shot('04-人工接管',true);
 await click('stop');await expect('仅发这一次');await click('send');await expect('等待选择');await check('body','已停发');
 await click('edit');await page.locator('#distance').fill('1888');await page.locator('#direction').selectOption({label:'左偏'});await page.locator('#angle').fill('1.23');await wait();await page.reload();await expect('已停发');assert.equal(await page.locator('#distance').inputValue(),'1888');
 await click('return');await expect('最近目标');await click('settings');
 await page.locator('#cfg-host').fill('192.0.2.17');await click('plcTab');await page.locator('#cfg-forward').fill('5100');await page.locator('#cfg-order').selectOption('ABCD');
 await click('cfgSave');await expect('已保存并应用');await click('workTab');await shot('05-识别参数',true);
 await click('legacyTab');await check('body','示教器');await check('body','高度差 Y');await shot('09-协议参数',true);await click('home');await click('trigger');await wait();await click('logs');await expect('5101');
 await page.locator('#query').fill('4011');await wait();await check('#ioContent','127.0.0.1');await check('#ioContent','原单');await shot('06-改址追查',true);
 await click('events');await expect('操作与回传记录');await click('home');await click('scene-empty');await expect('范围内无桶');await click('radar');await expect('雷达数据中断');await click('radar');await click('scene-abc');
 await size(1280,720);await shot('07-小屏',true);await size(1024,768);await shot('08-1024',true);
 await click('advanced');await click('startupHigh');await expect('来源待核对');await click('highSkip');await click('teach');await wait();await click('logs');await click('events');await expect('示教存档完成');
 await page.locator('.log').filter({hasText:'示教存档完成'}).first().click();await shot('10-示教完成',true);
 const fileReady=page.waitForEvent('download');await page.locator('[data-do^="archive-"]').click();await (await fileReady).saveAs(path.resolve('验证/1.0.3/工作台模拟示教.zip'));
 console.log("Controls, filtering, remap, history, CSV, offline and manual restart OK");
}).catch(e=>{console.error(e);process.exitCode=1})

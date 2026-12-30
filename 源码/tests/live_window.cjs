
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
 const until=async s=>await page.getByText(s,{exact:false}).first().waitFor({state:'visible'});
 await check('body','离线模拟');await click('settings');

 await page.locator('#cfg-source').selectOption('test');
 await page.locator('#cfg-src').fill('127.0.0.2');await page.locator('#cfg-host').fill('127.0.0.1');
 await page.locator('#cfg-srcPort').fill(process.argv[3]);await page.locator('#cfg-port').fill(process.argv[4]);
 await check('#mbButtons','保存并连接');await click('connect-mb');
 const card=async(sel,phrase)=>page.locator(sel).getByText(phrase,{exact:false}).first().waitFor({state:'visible',timeout:5300});
 const marker=async(key)=>{
   let name=path.join(process.argv[2],key);
   fs.writeFileSync(name+'.ask','1');
   for(let i=0;i<60;i++){
    if(fs.existsSync(name+'.ok'))return;
    await page.waitForTimeout(60);
   }
   throw Error('No physical server acknowledgement '+key);
 };
 await card('#mbInfo','4503 = 0');await check('#agvState','待连接');await marker('mb_only');
 await page.waitForTimeout(3300);await shot('13-只连Modbus',true);
 await click('disconnect-mb');await card('#mbState','已手动断开');
 await click('connect-agv');await card('#agvInfo','62 点');await marker('agv_only');
 await page.waitForTimeout(3300);await shot('14-只连激光',true);
 await click('connect-mb');await card('#mbInfo','4506 = 0');await marker('both');
 await page.waitForTimeout(3300);await shot('15-两侧单独测试',true);
 await click('disconnect-agv');await card('#agvState','已手动断开');await check('#mbState','已连接 · 只读');
 await click('disconnect-mb');await marker('idle');
 await click('connect-agv');await card('#agvInfo','62 点');
 await click('disconnect-agv');await card('#agvState','已手动断开');
 console.log('Manual connect/disconnect: Modbus only, AGV only, both, neither, reconnect PASS');

 await page.locator('#cfg-source').selectOption('live');
 await page.locator('#cfg-src').fill('127.0.0.2');await page.locator('#cfg-host').fill('127.0.0.1');
 await page.locator('#cfg-srcPort').fill(process.argv[3]);
 await page.locator('#cfg-plcMode').selectOption('read');await page.locator('#cfg-port').fill(process.argv[4]);await click('cfgSave');
 await until('现场只读');await until('正在读激光');await until('已连接 · 只读');
 await page.waitForTimeout(3400);await shot('10-设备通信',true);
 await size(1024,768);await shot('11-设备通信小屏',true);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await size(1440,900);
 await page.reload();await until('1,600');await click('settings');
 assert.equal(await page.locator('#cfg-src').inputValue(),'127.0.0.2');
 assert.equal(await page.locator('#cfg-host').inputValue(),'127.0.0.1');
 await click('home');await until('1,600');await click('more');
 await page.waitForTimeout(3500);await check('body','laser1');await check('body','laser2');
 assert.ok(await page.locator('svg circle').count()>25);await shot('09-双雷达点云模拟输入',true);
 await click('settings');await page.locator('#cfg-plcMode').selectOption('write');await click('cfgSave');await until('现场读写');
 await click('home');await until('1,600');await wait();
 fs.writeFileSync(path.join(process.argv[2],'input.txt'),'1');
 await until('写应答');await click('logs');await until('16000');await check('#ioContent','127.0.0.1');await check('#ioContent','4503');await check('#ioContent','127.0.0.2');await page.waitForTimeout(3200);await shot('12-读写记录',true);
 const exported=page.waitForEvent('download');await click('csv');const dl=await exported;
 await dl.saveAs(path.resolve('验证/1.0.3/双地址通信明细.csv'));
 await page.keyboard.press('F2');await until('人工接管中');await click('home');await click('edit');await page.locator('#distance').fill('1750');await page.locator('#angle').fill('1.0');await page.locator('#direction').selectOption({label:'左偏'});await wait();await click('send');await until('等待选择');await click('stop');await until('已停发');
 console.log('SOURCE TO WINDOW PASS');
}).catch(e=>{console.error(e);process.exitCode=1})

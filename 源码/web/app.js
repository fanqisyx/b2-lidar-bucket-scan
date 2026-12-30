
'use strict';
const $=i=>document.getElementById(i), esc=v=>String(v??'').replace(/[&<>"']/g,a=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[a]));
const icons={dash:'M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z',hist:'M3 12a9 9 0 1 1 3 7 M3 5v7h6 M12 7v5l4 2',set:'M3 6h4m4 0h10M3 18h10m4 0h4M3 12h11m4 0h3 M11 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',hand:'M7 13V5a1.7 1.7 0 0 1 3.4 0v6-8a1.7 1.7 0 0 1 3.4 0v8-6a1.7 1.7 0 0 1 3.4 0v7-4a1.7 1.7 0 0 1 3.4 0v6c0 10-10 10-14 5L2 13a1.8 1.8 0 0 1 2.7-2.2z',pause:'M5 4h5v16H5z M14 4h5v16h-5z',play:'M5 3l15 9-15 9z',check:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0 M8 12l3 3 5-6',scan:'M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5M7 12h10 M12 7v10',bolt:'M13 2L4 14h7l-1 8 10-12h-8z',lab:'M8 3h8m-6 0v7L3 20q0 1 1 1h16q1 0 1-1l-7-10V3M7 15h10',send:'M2 4l20 8-20 8 4-8-4-8M6 12h15',retry:'M3 10a9 9 0 1 1 2 8M3 4v6h6'};
const icon=n=>n?`<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[n]}"/></svg>`:'';
const btn=(id,t,cls='',ic='')=>`<button type="button" data-do="${id}" class="${cls}">${icon(ic)}${t}</button>`,chip=(s,k='')=>`<span class="chip ${k}">${s}</span>`,dot='<i class="dot"></i>';

let s,points=[],page='home',advanced=false,focusLog=null,edit=null,more=false,tip='',connecting=false,storageOK=true;
let pageNo=0, eventRef='', tipTimer, editingValue=null, changedDraft=false, stamp=0, fetching=false, working=0, offlineLost=false;
const clock=()=>new Date().toLocaleTimeString('zh-CN',{hour12:false}),offline=()=>s.cfg.source==='offline',testMode=()=>s.cfg.source==='test';
const auto=()=>s.control==='auto',mode=()=>({auto:testMode()?'单独测试':'自动运行',hand:'人工接管中',stop:'已停发'})[s.control];
const good=()=>s.radar&&!s.expired, visible=()=>good()?points:[],included=p=>p.eligible,best=()=>visible().filter(included).sort((a,b)=>a.rawZ-b.rawZ||Math.abs(a.x)-Math.abs(b.x))[0];
const desc=p=>p?.none?'判定无桶':p? p.id+' · '+p.z+' mm · '+p.d+' '+p.a+'°':'无测量值';
const copy=o=>structuredClone(o);
function originText(p){let a=p?.origin;return a?[(a.ref?'源单 '+a.ref+' · ':''),a.f?'来源帧 #'+a.f+' · '+a.target:(a.target==='人工判无桶'?'人工判无桶':'人工输入'), ' · V'+a.v,' · '+a.time].join(''):'无独立草稿'}
const originalBtn=ref=>btn('trace-'+ref,'查原单','small flat');
function head(){
 const label='人工接管';
 const header=`<div class="brand"><svg class="logo" aria-hidden="true" viewBox="0 0 44 44"><rect width="44" height="44" rx="12" fill="#00756A"/><g stroke="#d3fff2" stroke-width="2.7" fill="none" stroke-linecap="round"><path d="M9 18Q22 3 35 18 M13 23Q22 13 31 23 M18 27Q22 23 26 27"/><circle cx="22" cy="33" r="1.9" fill="white"/></g></svg><h1>B2 桶位定位</h1></div><nav>${[['home','工作台','dash'],['logs','记录','hist'],['settings','参数','set']].map(([id,t,ic])=>btn(id,t,page===id?'on':'',ic)).join('')}</nav>
 <div class="row modes">${chip(dot+mode(),auto()?'':s.control==='stop'?'err':'orange')}${btn('control',label,'gold','hand')}${btn('stop','停发','red','pause')}</div>`;
 if($('head').innerHTML!==header && $('head').dataset.render!==header){$('head').innerHTML=header;$('head').dataset.render=header}
 const state=(t,v,k)=>`<div class="row ${v?'ok':'bad'}">${dot}${t} ${v?'在线':linkLabel(k)}</div>`;
 $('status').innerHTML=`<div class="designation"><span class="onlydemo">${offline()?'离线模拟':testMode()?'测试只读':s.cfg.plcMode==='write'?'现场读写':s.cfg.plcMode==='read'?'现场只读':'仅雷达'}</span><b>${testMode()?'无自动回传':auto()?(s.cfg.launch&&s.cfg.work?'登录自动工作':'本次自动工作'):'人工决定优先'}</b><span class="optional">／ B2</span></div>${state('AGV 激光',good(),'agv')}${state('Modbus',s.plc,'mb')}<span class="optional">规则 V${s.ver}</span><time class="code clock" id="time">${clock()}</time>`;
 let b='';
 let overlaps=validate(s.cfg).err.filter(t=>t.includes('重叠'));if(overlaps.length)b+='<div class="banner warn">当前地址有重叠，后写值可能覆盖先写值。'+esc(overlaps.join('。'))+'</div>';
 if(!auto())b+=`<div class="banner warn own"><div class="row flow">${btn('return','交回自动','small main','play')}<b>${s.control==='stop'?'已停发，后台重试也已停止。':'由你决定，自动回传及重试已暂停。'}</b></div><span class="tiny">${s.draft?'交回时草稿存入记录，不发送。':'重启保留，交回后只处理新请求。'}</span></div>`;
 if(!testMode()&&s.high)b+=`<div class="banner warn"><b>${s.highCfg?currentPort(s.highCfg)+'　'+s.highCfg.trig:'旧触发'} 已为 1，来源待核对</b><span class="row flow">${originalBtn(s.highRef)}${s.highCfg&&s.highVersion!==s.ver?'<b>原配置 V'+s.highVersion+' · 前向 '+range(s.highCfg,'forward')+'</b>':''}${btn('highTake',s.highVersion!==s.ver?'按原配置处理':'按新请求处理','small')}${btn('highSkip','按旧请求忽略','small')}${offline()?btn('fall','模拟回到 0','small'):''}</span></div>`;
 if(!testMode()&&s.teach){
  const t=s.teach,phase={acquiring:'等待触发后的新帧',publishing:'正在发布本次测量',saving:'正在保存并校验三份文件',held:'请求待人工处理，尚未发布',failed:'存档未完成，保持请求，等待外部复位',interrupted:'本单已中止，未清零',ack:t.held?'存档完成，已暂停回写':'存档完成，清零未确认时仅重试回写'};
  const action=t.ready?btn('teachAck','仅回写本单','small'):t.phase==='held'?btn('teachTake','人工执行本次示教','small'):'';
  b+=`<div class="banner warn"><span><b>${t.ref} · ${t.cfg?currentPort(t.cfg)+'　'+t.cfg.teach:'旧地址未记录'}</b>　${phase[t.phase]||'上次请求待核对'}${t.error?'　'+esc(t.error):''}</span><span class="row flow">${originalBtn(t.ref)}${action}${btn('teachClose','结束跟踪，不清零','small')}${offline()?btn('teachFall','模拟外部复位','small'):''}</span></div>`;
 }
 if(!testMode()&&s.teachClosed)b+=`<div class="banner warn"><b>${s.teachClosed} · ${s.cfg.teach} 仍为 1，本地已结束，同一高位不重复响应</b>${originalBtn(s.teachClosed)}${offline()?btn('teachFall','模拟外部复位','small'):''}</div>`;
 if(!offline()){
 let issues=[s.error&&('AGV '+agvEndpoint(s.cfg)+'　'+s.error),s.plcError&&('Modbus Server '+endpt(s.cfg)+'　'+s.plcError),s.ioError].filter(Boolean).map(esc);
 if(issues.length)b+='<div class="banner warn">'+issues.join('　·　')+'</div>';

 }
 updateLinkInfo();
 $('banners').innerHTML=b
}


function plot(){
 const x=316,y=411,k=.105, w=s.cfg.x*k,h=s.cfg.z*k, scale=h>360||w>235;
 const t=(x,y,s,c='#b3cad8',z=15,pos='start',weight=500)=>`<text x="${x}" y="${y}" fill="${c}" font-size="${z}" font-weight="${weight}" text-anchor="${pos}" dominant-baseline="central">${s}</text>`;
 const line=(x,y,u,v,c,l=1,d='')=>`<path d="M${x} ${y}L${u} ${v}" stroke="${c}" stroke-width="${l}" stroke-dasharray="${d}"/>`;
 let graphic=`<defs><pattern id="grid" x="${x}" y="${y}" width="26.25" height="26.25" patternUnits="userSpaceOnUse"><path d="M26.25 0H0V26.25" fill="none" stroke="#274558" stroke-width="0.8" opacity=".65"/></pattern><linearGradient id="zone" x2="0" y2="1"><stop stop-color="#28ddbb" stop-opacity=".14"/><stop offset="1" stop-color="#28ddbb" stop-opacity=".27"/></linearGradient></defs><rect x="77" y="13" width="480" height="465" rx="6" fill="url(#grid)"/>`;
 for(let j=0;j<=3;j++){let py=y-j*105;graphic+=line(75,py,557,py,'#436071',1,j?'4 6':'')+t(63,py,j?j+',000':'0','#a5bfcd',15,'end')}
 graphic+=t(62,37,'mm','#9dbac9',14,'end')+`<rect x="${x-w}" y="${y-h}" width="${w*2}" height="${h}" fill="url(#zone)" stroke="#4adabc" stroke-width="1.8" stroke-dasharray="6 5"/>`+line(x,26,x,y,'#97c1d2',1.5,'7 6')+`<path d="M310 29L316 15L322 29Z" fill="#97c1d2"/>`+t(335,22,'车头方向','#b8d0dc',14);
 if(more)for(let [xx,zz] of s.cloud)graphic+='<circle cx="'+(x+xx*k)+'" cy="'+(y-zz*k)+'" r="1.9" fill="#ffdb78"/>';
 const pick=auto()?best()?.id:s.draft?.id;
 for(const p of visible()){
  const X=x+p.x*k,Y=y-p.z*k,chosen=p.id===pick,ok=included(p),col=chosen?'#65f2ca':ok?'#8bbce9':'#a4b4be',r=(p.diameter||s.cfg.dia)*k/2;
  if(chosen)graphic+=line(x,y,X,Y,'#6bdfc1',2.5);
  graphic+=`<g class="object" tabindex="0" role="button" aria-label="查看 ${p.id} 桶" data-do="point-${p.id}"><circle class="ring" cx="${X}" cy="${Y}" r="${r}" fill="${chosen?'#0a5e59':ok?'#285782':'#3b5365'}" fill-opacity=".56" stroke="${col}" stroke-width="2.1"/><circle cx="${X}" cy="${Y}" r="${r*.89}" fill="none" stroke="${col}" opacity=".26"/>`;
  graphic+=`<circle cx="${X}" cy="${Y}" r="6" fill="${col}" stroke="#0d2232" stroke-width="2"/>`;
  let left=p.x<-450||p.x>1000,xx=left?X-76:X+89,yy=left?Y+15:Y-12;
  graphic+=line(X+(left?-10:10),Y,xx+(left?0:-17),Y,col,1.3)+t(xx,yy,p.id+'  '+(chosen?(auto()?'选中':'人工'):!ok?'超界':p===best()?'自动首选':'候选'),col,18,left?'end':'start',700)+t(xx,yy+26,p.z.toLocaleString('en-US')+' mm','#cfdee6',15,left?'end':'start')+'</g>'
 }
 graphic+=`<g transform="translate(${x},${y})"><rect x="-45" y="-27" width="90" height="59" rx="9" fill="#182f42" stroke="#5f7b8c"/><rect x="-37" y="-43" width="74" height="93" rx="13" fill="#d1e2e8" stroke="#f1fbff" stroke-width="2"/><rect x="-29" y="-34" width="58" height="74" rx="9" fill="#375367"/><rect x="-20" y="-43" width="40" height="5" rx="2" fill="#4cf6c9"/><path d="M-7 -15L0 -23L7 -15" fill="none" stroke="white" stroke-width="3"/><circle cx="0" cy="0" r="5" fill="#102838" stroke="#70ffe8" stroke-width="2"/>${t(0,22,'B2','#ffffff',17,'middle',700)}</g>`+line(x+7,y,x+72,y,'#859faa',1.3)+t(x+81,y,'车中 O','#c0d9e4');
 return `<div class="panel plot"><div class="between plotHead"><h2>车前俯视图</h2><div class="row"><span class="caption">${good()?`观测 #${s.frame}`:'暂无新帧'}</span>${offline()?'':btn('more',more?'隐藏扫描点':'显示扫描点','flat')}</div></div><div class="plotBody"><svg viewBox="0 0 610 482" role="group" aria-label="车前桶心位置和范围，点击桶可查看详情">${graphic}</svg></div><div class="plotFooter"><span><i class="key"></i>左右 ±${s.cfg.x} mm　前方 ${s.cfg.z} mm</span><span>${scale?'范围超出图幅':auto()?'点桶看依据':'点桶可改选'}</span></div></div>`
}
function decision(){
 const p=best(),avail=good(),cnt=visible().filter(included).length,title=connecting?'正在连接':!avail?(!offline()&&!s.channels.agv.wanted?'激光'+linkLabel('agv'):s.radar?'观测已过期':'雷达数据中断'):p?'最近目标':'范围内无桶';
 return `<section class="panel decision">
 <div class="between"><div class="hero">${p?`<span class="target">${p.id}</span>`:''}<h2>${title}</h2></div>${chip(!avail?'无新观测':p?'本次观测':'正常空场',avail?(p?'':'gray'):'err')}</div>
 ${p?`<div class="metrics"><div><div class="label">前向距离</div><div class="metric">${p.z.toLocaleString('en-US')} <small>mm</small></div></div><div><div class="label">水平偏角 <span class="dir">${p.d==='正前'?'↑':p.d==='右偏'?'↗':'↖'} ${p.d}</span></div><div class="metric angle">${p.a}<span class="deg">°</span></div></div></div>
 <div class="why">${icon('check')}<span>桶心${p.x===0?'居中':p.x>0?'偏右':'偏左'} ${Math.abs(p.x)} mm，${cnt===1?'只有该桶在范围内':cnt+' 只桶在范围内，'+p.id+' 最近'}。</span></div>`:
 `<div class="empty"><h2>— mm　／　— °</h2><p class="dim">${connecting?'启动后自动等待新观测，无需手动初始化。':avail?'雷达正常，范围内没有合格的桶心。':s.radar?'旧帧已撤下，等待新帧。可手动重测。':!offline()&&!s.channels.agv.wanted?'进入「参数 → 设备通信」，可单独连接 AGV 激光。':'上次数据已撤下。检查雷达供电和连接，恢复后等新帧。'}</p></div>`}
 <div class="between flow rule"><span class="dim">${avail?'本机预览 · 未触发不回传':'无有效距离或角度'}</span><div class="row">${btn('explain','选桶依据','flat')}${btn('measure','重测一次','', 'scan')}</div></div>
 </section>`
}
function manual(){
 let p=s.draft,autoP=best();
 return `<section class="panel decision editing">
 <div class="between flow"><h2>人工决定${p?' · '+(p.none?'无桶':esc(p.id)):''}</h2>${chip(p?.old?'保留草稿 · 未发':p?'人工草稿 · 未发':'等待选择','orange')}</div>
 <div class="tiny">雷达建议　${good()?autoP?desc(autoP):'范围内无桶':'不可用，可手填'}　${btn('measure','重测','small flat')}</div>
 <div class="picks">${visible().map(o=>btn('pick-'+o.id, o.id+' 桶'+(!included(o)?' · 越界':''),p?.id===o.id?'active':'')).join('')}${btn('edit','手填',p?.id==='手填'?'active':'')}${btn('empty','判无桶',p?.none?'active':'')}</div>
 ${p&&!p.none?`<div class="manualInput"><label>前向 / mm<input id="distance" inputmode="decimal" value="${esc(p.z)}"></label><label>方向<select id="direction">${['右偏','左偏','正前'].map(t=>`<option ${p.d===t?'selected':''}>${t}</option>`).join('')}</select></label><label>角度 / °<input id="angle" inputmode="decimal" value="${esc(p.a)}"></label></div>`:''}
 <div class="notice ${p?'warn':'subtle'}"><span id="advice">${advice()}</span>${p?'<div class="actionSource">'+esc(originText(p))+'</div>':''}</div>
 <div class="btns">${btn('discard','放弃草稿')}${btn('send',s.control==='stop'?'仅发这一次，保持停发':'人工单发一次','main','send')}</div></section>`
}
function advice(){
 let p=s.draft,o=points.find(q=>q.id===p?.id);
 return (p?.old?'保留自旧观测或旧配置。':'')+(p?.none?'人工判无桶，不沿用旧数。':!p?'可重新选桶、手填或判无桶。':o&&!included(o)?'桶心超界，你仍可单发。':!o||o!==best()?'与自动结果不同，以你的决定为准。':'可直接修改。')+(offline()?' 离线模拟，不向现场发送。':testMode()||s.cfg.plcMode!=='write'||!s.channels.mb.wanted?' 当前通道未开放写入。':' 发往 '+esc(currentPort(s.cfg))+'，失败不自动补发。')
}
function transfer(){
 let p=s.pending,l=s.last;
 const t=p?`${p.ref} · ${p.value?.id||'无桶'} · ${p.cancelled?'已撤销后续发送':p.sent?'部分写入，等待回执':'处理中，可接管'}`:testMode()?'单独测试 · 只读':!auto()?'自动回传已暂停':!offline()&&s.channels.mb.phase==='paused'?'Modbus 已手动断开':!offline()&&s.cfg.plcMode==='off'?'Modbus 已关闭':!s.plc?'Modbus 中断，等待重连':!offline()&&s.cfg.plcMode==='read'?'仅读取，不回写':s.high?'启动高位待处置':connecting?'正在初始化':good()?'等待 Modbus 触发':'等待新观测';
 return `<section class="panel transfer"><div class="between flow"><h3>Modbus 回传</h3>${chip(t,p||!auto()||!s.plc||s.high?'orange':'gray')}</div>
 <div class="deviceLine between flow"><span>Modbus Server　<b class="code">${currentPort(s.cfg)}</b> · 读 ${s.cfg.trig}</span>${btn('io','读写明细 ›','flat')}</div>
 <div class="last"><div><span class="tiny">${l?'上一笔　'+l.time:'本次启动尚无回传记录'}</span>${l?`<div class="task">${esc(l.ref+'　'+l.label)}</div><span class="tiny">${esc(l.text)}</span>${l.cfg?`<div class="tiny">该单　${currentPort(l.cfg)}　${btn('trace-'+l.ref,'看明细','small flat')}</div>`:''}`:''}</div>${btn('logs','查看记录 ›','flat')}</div>
 ${p?`<div class="btns actions">${btn('abort','取消本单','small red')}</div>`:''}
 </section>`
}

function why(){
 return `<div class="panes"><div>${plot()}</div><section class="panel pad detail"><div class="between"><h2>选桶依据</h2>${btn('home','返回工作台','small')}</div><p>从车中向前 ${s.cfg.z} mm，左右各 ${s.cfg.x} mm。只比较桶心在界内的前向距离。</p>${visible().map(p=>`<div class="notice ${p===best()?'why':'subtle'} between flow"><div><b>${p.id} 桶　${p===best()?'自动首选':included(p)?'距离更远':'桶心越界'}</b><p>${p.z} mm，${p.x<0?'左':'右'} ${Math.abs(p.x)} mm，${p.d} ${p.a}°</p>${offline()?'':`<span class="tiny">直径 ${p.diameter.toFixed(1)} mm · ${p.count} 点 · 拟合 RMS ${p.rms.toFixed(2)} mm</span>`}</div>${btn('pick-'+p.id,auto()?'接管并选 '+p.id:'选 '+p.id,'small')}</div>`).join('')||'<p>当前无可用桶心。</p>'}<p class="tiny">查看不会更改输出。接管选桶后仍由你决定是否单发。</p></section></div>`
}


const titles={source:'运行模式',plcMode:'Modbus 工作方式',src:'AGV 的 IP 地址',srcPort:'AGV 端口',lasers:'使用雷达',hz:'采集频率 / Hz',age:'最长帧龄 / ms',skew:'多雷达允许时差 / ms',zero:'SRC 零时刻 / Unix 毫秒（选填）',mirror:'镜像扫描角',centerF:'旋转中心向前偏移 / mm',centerL:'旋转中心向左偏移 / mm',heading:'车头相对 SRC 左偏 / °',dia:'标称桶径 / mm',dmin:'最小桶径 / mm',dmax:'最大桶径 / mm',points:'最少拟合点数',rms:'最大拟合 RMS / mm',archiveDays:'记录保留 / 天',poll:'轮询间隔 / ms',timeout:'通信超时 / ms',height:'高度差 Y / mm',comp:'距离补偿 / mm',teachMode:'示教器请求',ioOn:'启用独立 TCP 触发',ioIP:'本机监听 IP',ioPort:'监听端口',lowMode:'按拟合误差启用 3 / 4',lowRms:'低置信 RMS / mm',camX:'原相机右移 / mm',camF:'原相机前移 / mm',near:'近远分界 / mm',launch:'当前用户登录时运行',work:'程序启动后自动工作',x:'左右各 / mm',z:'车中向前 / mm'};
const opts={
 source:[['offline','离线模拟 · 无设备通信'],['test','单独测试 · 手动连接'],['live','现场 · 自动连接']],
 plcMode:[['off','关闭'],['read','只读'],['write','读写 · 启用回传']],
 lasers:['laser1,laser2','laser1','laser2','laser3','laser1,laser3','laser2,laser3','laser1,laser2,laser3'].map(x=>[x,x]),

 teachMode:[['archive','定位并存档，完成后清零'],['off','不使用']]

};
function field(k){
 if(typeof edit[k]==='boolean')return `<label class="switch"><input type="checkbox" id="cfg-${k}" data-cfg="${k}" ${edit[k]?'checked':''}>${titles[k]}</label>`;
 if(opts[k])return selectPlc(k,titles[k],opts[k]);
 return inputPlc(k,titles[k],'decimal')
}
function part(name,ids,hint){
 return `<section class="panel pad f"><h2>${name}</h2><div class="fieldGrid">${ids.split(' ').map(field).join('')}</div><div class="asideNote">${hint}</div></section>`
}
function operation(){
 return `<div style="display:grid;gap:14px">${settingsPane==='work'?
 part('启动与存档','launch work archiveDays','连接方式和两个设备地址在「设备通信」中设置。人工接管或停发优先于自动工作。勾选登录运行会修改当前用户的 Windows 启动项。')+
 part('选择范围与车体标定','x z centerF centerL heading','桶心按前向距离排序，压线计入。偏移以 SRC 车体原点为参考，现场需核对正向、旋转中心和安装外参。')+
 part('AGV 激光校正','zero mirror','使用只读 1009 激光查询。零时刻留空时以请求耗时、到达时间与采样时间递增检查新鲜度，无法单独证实设备端延迟。')+
 part('圆拟合','dia dmin dmax points rms','按毫米填写，雷达所在高度的实际桶径以现场测量为准。'):
 part('中心距离与前向距离','height comp','中心距离 = |√(X² + Y² + Z²) + 补偿|，单位 mm。前向 Z 单独以绝对值 × 10 发送。两项均按 DINT 写入。')+
 part('低置信度判定','lowMode lowRms camX camF near','圆拟合 RMS 超过低置信阈值时，按原相机位置到桶心的水平距离区分。小于分界写 3，达到分界写 4。高度差和补偿不参与分界。超过最大拟合 RMS 的圆先剔除。')+
 part('示教器与独立触发','teachMode ioOn ioIP ioPort','示教请求取新帧并发布。原始点云、识别图和测量数据全部保存后清零，检测状态另看结果寄存器。独立 TCP 触发忙时记录并忽略。')}
 <div class="row flow">${btn('backup','导出当前参数')}${btn('import','载入参数到草稿')}<input hidden type="file" id="configFile" accept=".json"><span class="tiny">载入后检查目标地址，点「保存并应用」才会切换。</span></div></div>`
}


const scheme=[
 ['trig','定位触发',4503,1,'读','非 1 → 1 触发，PLC 复位'],
 ['teach','示教器触发 / 完成',4506,1,'读写','读 1 请求，存档完成写 0'],
 ['state','检测状态',4003,1,'写','UINT16 · 先置 0，最后写终态'],
 ['yaw','水平偏角',4004,2,'写','REAL · 弧度绝对值'],
 ['dist','补偿后中心距离',4006,2,'写','DINT · 三维距离，mm'],
 ['offset','横向 X',4008,2,'写','DINT · mm × 10'],
 ['forward','前向 Z',4010,2,'写','DINT · mm × 10'],
 ['turn','旋转方向',4012,1,'写','INT16 · −1 顺时针，1 逆时针'],
 ['move','移动方向',4014,1,'写','INT16 · −1 朝桶，1 反向']
];
const plcDefaults={order:'CDAB',base:0,...Object.fromEntries(scheme.map(d=>[d[0],d[2]]))};
const classes=Object.fromEntries(scheme.map(a=>[a[0],a]));
let settingsPane='net',logPane='io',ioFocus=null,query='',filter='business',copyMessage='',saveNote='';
const endpt=c=>`${c.host}:${c.port}`,when=()=>{let d=new Date();return [d.getFullYear(),('0'+(d.getMonth()+1)).slice(-2),('0'+d.getDate()).slice(-2)].join('-')+' '+d.toTimeString().slice(0,8)+'.'+String(d.getMilliseconds()).padStart(3,'0')};
function ioTag(dir){return `<b class="dirTag ${dir==='读'?'rd':dir==='写'?'wr':'both'}">${dir}</b>`}
function range(c,id){
 let n=+c[id];return classes[id][3]===2?`${n}–${n+1}`:`${n}`
}
function currentPort(c){return `${esc(endpt(c))}　站 ${esc(c.unit)}`}
function validate(c){
 let bad={},used={},err=[],changes=[];
 const invalid=(k,msg)=>{bad[k]=true;err.push(msg)};
 const int=(v,a,b)=>/^\d+$/.test(String(v))&&+v>=a&&+v<=b;
 for(const [k,p,label] of [['src','srcPort','AGV'],['host','port','Modbus Server']]){
  const ip=String(c[k]??'');
  if(!/^(\d{1,3}\.){3}\d{1,3}$/.test(ip)||ip.split('.').some(a=>+a>255||a!==String(+a)))invalid(k,label+' 的 IP 地址格式错误，请输入完整 IPv4 地址');
  if(!int(c[p],1,65535))invalid(p,label+' 端口范围 1–65535')
 }
 if(!int(c.unit,0,255))invalid('unit','站号范围 0–255');
 const base=+c.base;
 for(const [id,title,,len] of scheme){
  if(!int(c[id],base,65536+base-len)){invalid(id,title+'起址范围 '+base+'–'+(65536+base-len));continue}
  for(let j=0;j<len;j++){let a=+c[id]+j,other=used[a];if(id!=='trig'&&[4013,4015].includes(a))invalid(id,`${a} 为保留地址，不能写入`);if(other){bad[other]=true;invalid(id,`${a} 重叠，${classes[other][1]} 与 ${title} 共用一个字`)}used[a]=id}
 }
 if(!Number.isFinite(+c.x)||!Number.isFinite(+c.z)||+c.x<=0||+c.z<=0)invalid('x','左右和前方范围必须大于零');
 for(let [k,t] of [...scheme.map(a=>a.slice(0,2)),['host','Modbus Server IP'],['port','Modbus 端口'],['unit','站号'],['order','字序'],['base','地址基准'],['x','左右'],['z','前方'],['work','自动工作'],['launch','登录运行'],...Object.entries(titles).filter(([k])=>!['work','launch','x','z'].includes(k))]){
  let show=(x)=>typeof x==='boolean'?(x?'开':'关'):esc(opts[k]?.find(o=>String(o[0])===String(x))?.[1]??x);
  if(String(c[k])!==String(s.cfg[k]))changes.push(`${t} ${show(s.cfg[k])} → ${show(c[k])}`)
 }
 return {err:[...new Set(err)],bad,changes}
}
function diffs(c){
 const v=validate(c);
 if(v.err.length&&v.err.every(t=>t.includes('重叠')))return `<b>地址重叠</b>　${esc(v.err.join('。'))}。同一地址后写的值会覆盖先写的值。${v.changes.length?btn('allowOverlap','按此配置演练','small'):'当前为重叠演练配置。'}`;
 if(v.err.length)return `<b>当前配置未改变</b>　${esc(v.err.join('。'))}。草稿保留，可继续修改。`;
 return (v.changes.length?`<b>待应用 ${v.changes.length} 项</b>　${v.changes.join('　·　')}${s.pending?'。应用将撤销在途单未发部分。':''}${s.teach?'。旧示教器请求保留原地址。':''}`:saveNote||`已应用 V${s.ver}　AGV　${esc(agvEndpoint(s.cfg))}　　Modbus Server　${currentPort(s.cfg)}`)
}
function inputPlc(k,t,kind='numeric'){
 return `<label>${t}<input autocapitalize="off" autocomplete="off" id="cfg-${k}" data-cfg="${k}" inputmode="${kind}" value="${esc(edit[k])}"></label>`
}
function selectPlc(k,t,choices){
 return `<label>${t}<select id="cfg-${k}" data-cfg="${k}">${choices.map(([v,name])=>`<option value="${v}" ${edit[k]==v?'selected':''}>${name}</option>`).join('')}</select></label>`
}
function spanText(id,c){return !/^\d+$/.test(''+c[id])?'—':`${classes[id][3]===2?'至 '+(+c[id]+1):'单字'}`}
function regRow([id,title,,len,dir,note]){
 return `<div class="regRow" id="row-${id}"><div class="reglabel">${ioTag(dir)}<label for="cfg-${id}">${title}</label></div><div class="reginput"><input id="cfg-${id}" data-cfg="${id}" aria-label="${title}起始地址" inputmode="numeric" value="${esc(edit[id])}"><span class="${len===1?'tiny':'tail'}" id="end-${id}">${spanText(id,edit)}</span></div><span class="tiny regnote">${note}</span></div>`
}

const agvEndpoint=c=>`${c.src}:${c.srcPort}`;

function linkLabel(k){
 const ch=s.channels[k],a=k==='agv';
 if(offline())return (a?s.offRadar:s.offPlc)?'模拟在线':'模拟断开';
 if(a&&s.expired)return '观测过期';
 if(ch.phase==='online')return a?'正在读激光':testMode()||s.cfg.plcMode==='read'?'已连接 · 只读':'已连接 · 读写';
 return ({idle:'待连接',connecting:'连接中',paused:'已手动断开',off:'未启用',failed:'连接失败',retry:'重连中',stale:'观测过期'})[ch.phase]||'未连接'
}
function deviceState(k){
 const ch=s.channels[k],ok=k==='agv'?good():s.plc;
 return chip(dot+linkLabel(k),ok?'':['failed','retry','stale'].includes(ch.phase)||s.expired&&k==='agv'?'err':ch.phase==='connecting'?'orange':'gray')
}
function linkDetail(k){
 const ch=s.channels[k],a=k==='agv';
 if(offline())return '当前为离线模拟，不访问设备。';
 if(ch.phase==='idle')return a?'连接后显示最新帧和扫描点数。':'连接后显示触发寄存器的实际读值。';
 if(ch.phase==='paused')return '已断开。点击「连接」恢复通信。';
 if(ch.phase==='off')return '自动连接已关闭，可切换为单独测试。';
 if(ch.phase==='connecting')return a?'正在等待有效的 AGV 激光帧…':'正在读取触发寄存器…';
 const warn=ch.phase==='retry'||ch.phase==='failed'||ch.phase==='stale'||(a&&s.expired);
 return `<span class="${warn?'attention':''}"><span class="code">${esc(ch.when.slice(11))}</span>　${esc(ch.detail)}</span>`
}
function linkButtons(k){
 const staged=edit?.source==='test'&&validate(edit).changes.length>0;
 let label=staged?'保存并连接':offline()?'模拟连接':'连接';
 return `<div class="linkControls" id="${k}Buttons">${btn('connect-'+k,label,'main')}${btn('disconnect-'+k,offline()?'模拟断开':'断开','cutLink')}</div>`
}
function deviceHint(c){
 if(c.source==='offline')return '不访问实际设备。需要单独验证时，请选择「单独测试」。';
 if(c.source==='test')return '只连接你选择的设备。Modbus 只读触发值，不发送结果。';
 if(c.plcMode==='off')return '自动连接 AGV。Modbus 已关闭。';
 return (c.plcMode==='read'?'自动连接两台设备，仅读取数据。':'自动连接两台设备，收到触发后回传结果。')+'网络中断会重连，手动断开后保持断开。'
}
function deviceTools(k){
 return `<div class="linkActions">${linkButtons(k)}<div class="row flow">${k==='agv'?btn('measure','重新采集','flat')+btn('workTab','安装与标定 ›','flat'):btn('plcTab','设置寄存器','flat')+btn('readNow','读触发值','flat')+btn('io','记录 ›','flat')}</div></div>`
}
function updateLinkInfo(){
 for(const k of ['agv','mb']){
   if($(k+'State'))$(k+'State').innerHTML=deviceState(k);
   if($(k+'Info'))$(k+'Info').innerHTML=linkDetail(k)
 }
}
function updateDraftLinks(){
 if(!$('routeHint'))return;
 $('routeHint').textContent=deviceHint(edit);
 for(const k of ['agv','mb']){
   if($(k+'Buttons'))$(k+'Buttons').outerHTML=linkButtons(k)
 }
 const picker=$('cfg-plcMode');
 if(picker){
   picker.parentElement.hidden=edit.source==='test';
   $('readOnlyTest').hidden=edit.source!=='test'
 }
}

function devices(c){
 const a=s.cfg;
 return `<div class="network">
 <div class="modeBox panel f">${field('source')}<div id="routeHint">${deviceHint(c)}</div></div>
 <div class="connections">
 <section class="panel pad f conn agvCard">
 <div class="between"><div class="row"><span class="routeIcon">${icon('scan')}</span><h2>AGV 激光数据</h2></div><span id="agvState">${deviceState('agv')}</span></div>
 <p class="routeText">从 AGV 控制器读取车载激光雷达点云</p>
 <div class="ipRow">${field('src')}${field('srcPort')}</div>
 <div class="pair">${field('lasers')}${field('hz')}</div>
 <div class="pair">${field('age')}${field('skew')}</div>
 <div class="connFoot"><span>当前生效</span><b class="code">${esc(agvEndpoint(a))}</b><span class="tiny">SRC 1009 · 仅读取</span></div>
 <div class="linkInfo" id="agvInfo">${linkDetail('agv')}</div>${deviceTools('agv')}
 </section>
 <section class="panel pad f conn mbCard">
 <div class="between"><div class="row"><span class="routeIcon">${icon('bolt')}</span><h2>Modbus Server</h2></div><span id="mbState">${deviceState('mb')}</span></div>
 <p class="routeText">从服务器读取触发寄存器，向同一服务器写入定位结果</p>
 <div class="ipRow">${inputPlc('host','Modbus Server 的 IP 地址','decimal')}${inputPlc('port','Modbus 端口')}</div>
 <div class="pair">${field('plcMode').replace('<label>',c.source==='test'?'<label hidden>':'<label>')}<label id="readOnlyTest" ${c.source==='test'?'':'hidden'}>测试权限<input value="只读 · 不写寄存器" readonly></label>${inputPlc('unit','站号 Unit ID')}</div>
 <div class="pair">${field('poll')}${field('timeout')}</div>
 <div class="connFoot"><span>当前生效</span><b class="code">${esc(endpt(a))}</b><span class="tiny">站 ${a.unit} · 触发 ${a.trig}</span></div>
 <div class="linkInfo" id="mbInfo">${linkDetail('mb')}</div>${deviceTools('mb')}
 </section></div>
 <div class="tiny">连接使用上方生效地址。单独测试时可点「保存并连接」直接试一台，另一台保持原状。</div>
 </div>`
}
function settings(){
 const c=edit||(edit={...s.cfg}),r=validate(c),plc=settingsPane==='plc';
 return `<div class="between flow bar"><div class="row tabs">${[['net','设备通信'],['plc','Modbus 寄存器'],['work','启动与识别'],['legacy','兼容设置']].map(([id,label])=>btn(id+'Tab',label,settingsPane===id?'on':'')).join('')}</div>
 <div class="row flow cfgactions">${btn('cfgDefault',plc?'恢复默认寄存器':'撤销编辑','flat')}${btn('cfgUndo','回退上一版','')}${btn('cfgSave','保存并应用','main','check')}</div></div>
 <div class="noteline ${r.err.length?'err':r.changes.length?'warn':''}" id="cfgmsg" role="status">${diffs(c)}</div>
 ${settingsPane==='net'?devices(c):plc?`<div class="plcgrid"><section class="panel pad f plcnet"><div class="between flow"><h2>Modbus Server</h2>${chip('TCP','gray')}</div>
 <div><b class="code">${currentPort(c)}</b><p class="tiny">触发读取和结果回写都使用这个地址。</p>${btn('netTab','修改设备地址 ›','flat')}</div>
 <div class="pair">${selectPlc('base','地址基准',[[0,'从 0 开始'],[1,'从 1 开始']])}${selectPlc('order','双字字节序',['CDAB','ABCD','BADC','DCBA'].map(t=>[t,t]))}</div>
 <div class="notice subtle fine" id="addressHint">${addrHint(c)}</div>
 <div class="rule"><b>当前生效</b><p class="dim code">${currentPort(s.cfg)}　V${s.ver}</p></div>
 <div class="btns">${btn('readNow','读取触发值','','scan')}${btn('io','查读写记录','flat')}</div></section>
 <section class="panel regPanel"><div class="between regtitle"><h2>触发寄存器</h2><span class="tiny">输入起始地址，双字自动占用下一地址</span></div>${scheme.slice(0,2).map(regRow).join('')}
 <div class="between regtitle regSep"><h2>返回寄存器</h2><span class="tiny">地址可分别设置</span></div>${scheme.slice(2).map(regRow).join('')}</section></div>`:
 operation()}`
}

function addrHint(c){return `例如，定位触发地址 <b>${esc(c.trig)}</b> 对应报文地址 <b>${/^\d+$/.test(String(c.trig))?+c.trig-c.base:'—'}</b>。修改后请先保存再读取。`}
function cfgFeedback(){
 let v=validate(edit),m=$('cfgmsg');m.className='noteline '+(v.err.length?'err':v.changes.length?'warn':'');m.innerHTML=diffs(edit);
 document.querySelectorAll('[data-cfg]').forEach(el=>{el.setAttribute('aria-invalid',!!v.bad[el.dataset.cfg]);let tail=$('end-'+el.dataset.cfg);if(tail)tail.textContent=spanText(el.dataset.cfg,edit)});
 updateDraftLinks();
 if($('addressHint'))$('addressHint').innerHTML=addrHint(edit)
}

function openIO(ref=null){page='logs';logPane='io';ioFocus=ref;filter=ref?'all':'business';query=''}
const issue=r=>!['已读到','写应答','迟到应答'].includes(r.result);
function entries(p){
 const text=query.trim().toLowerCase();
 const hit=!/^\d+$/.test(text);
 return p.rows.filter(r=>(filter==='all'||filter==='business'||filter===r.dir||(filter==='err'&&issue(r)))&&(hit||(/^\d+$/.test(text)?(+text>=r.n&&+text<r.n+r.w):[classes[r.id][1],r.msg,r.result,r.dir].join(' ').toLowerCase().includes(text))))
}
const selectedIO=()=>s.traffic.filter(p=>entries(p).length>0||(!p.rows.length&&!query&&filter==='all'));
function frameInfo(p,r){
 if(!r.num)return {start:'—',count:'—'};
 const group=p.rows.filter(o=>o.num===r.num);return {start:Math.min(...group.map(x=>x.n))-p.cfg.base,count:group.reduce((v,x)=>v+x.w,0)}
}
function ioContent(){
 const pack=selectedIO(),p=pack.find(x=>x.ref===ioFocus)||pack[0];
 if(!p)return `<section class="panel pad emptyio"><h2>${query||filter!=='all'?'没有匹配的读写明细':'还没有 Modbus 读写记录'}</h2><p>${s.traffic.length?'可选「全部含轮询」查看周期读值，或按请求号、IP、寄存器地址查找。':'试着读一次触发值，或调整检索条件。'}</p><div class="row flow">${query||filter!=='all'?btn('clearFilters','清除筛选'):btn('readNow','读触发值')+(offline()?btn('trigger','模拟触发 '+s.cfg.trig,'main','bolt'):'')}</div></section>`;
 const cfg=p.cfg,rr=entries(p),changed=s.ver!==p.ver;
 let taking=pack.map(a=>`<button type="button" class="batch ${p===a?'active':''}" data-do="batch-${a.ref}"><span class="between"><strong>${a.ref}　${a.source}${a.cfg.source==='offline'?' · 模拟':''}</strong><span class="code tiny">${a.ts.slice(11,19)}</span></span><span class="code addr">${esc(endpt(a.cfg))}　站 ${a.cfg.unit}</span><span class="between"><span class="tiny">读 ${a.rows.filter(r=>r.dir==='读').length} 项　写 ${a.rows.filter(r=>r.dir==='写').length} 项</span><span class="mini ${a.rows.some(issue)?'orange':''}">${a.status}</span></span></button>`).join('');
 return `<div class="iogroup"><aside class="panel"><div class="between batchhead"><b>请求列表</b><span class="tiny">${pack.length} 笔</span></div><div class="batches">${taking}</div></aside>
 <section class="panel sheet"><div class="iounit"><div class="between flow"><h2>Modbus Server　${esc(endpt(cfg))} <small>站号 ${cfg.unit}</small></h2><span class="code tiny">${p.ts}　·　${p.ref}</span></div>
 <div class="between flow"><div class="tiny">${p.cfg.source==='offline'?'模拟':p.cfg.source==='test'?'单独测试':'现场'} · ${p.source}${p.summary?'　'+esc(p.summary):''}　/　V${p.ver}　${cfg.order}　${cfg.base} 基地址</div>${p.source!=='轮询'?btn('linkEvent-'+p.ref,'关联操作 ›','small flat'):'<span class="tiny">周期读取</span>'}</div>
 <div class="tiny">本单 AGV 配置　${esc(agvEndpoint(cfg))}　·　以下寄存器均在 Modbus Server 上</div>
 ${p.measurement?`<div class="linkInfo">中心 ${p.measurement.center_mm.toFixed(3)} mm → DINT ${p.measurement.distance_word}　·　前向 |Z| ${Math.abs(p.measurement.z_mm).toFixed(2)} mm × 10　·　状态 ${p.measurement.status}</div>`:''}
 ${validate(cfg).err.filter(t=>t.includes('重叠')).map(t=>`<div class="flags warn">${esc(t)}，按时间顺序核对覆盖情况。</div>`).join('')}${changed?`<div class="flags warn">原单 V${p.ver}，本页仍按原地址显示。当前 V${s.ver}　${currentPort(s.cfg)}。</div>`:''}</div>
 <div class="iotable"><div class="ioline ioheader"><span>时间 / 方向</span><span>寄存器 · 含义</span><span>各地址的原始值</span><span>换算或说明</span><span>结果</span></div>
 ${rr.map(r=>`<div class="ioline" data-addr="${r.n}"><div>${ioTag(r.dir)}<span class="timeCell">${r.when.slice(11)}</span>${r.done?`<small>回 ${r.done.slice(11)}</small>`:''}</div><div><b class="code">${range(cfg,r.id)}</b><small>${classes[r.id][1]}</small></div><div class="code raw">${r.words?r.words.map((v,i)=>`<div>${r.n+i} <span>=</span> <b>${v}</b></div>`).join(''):'—'}</div><div class="explain">${esc(r.msg)}</div><div class="${issue(r)?'attention':'oktext'}">${r.result}</div></div>`).join('')}</div>
 <div class="iofoot">${p.info?`<div>${esc(p.info)}</div>`:''}<div class="tiny">左侧读写项数含尝试。未发出只显示拟写值，未读到不填 0。当前显示 ${rr.length} / ${p.rows.length} 项。</div>
 <details><summary>报文地址、功能码与十六进制原始字</summary><div class="rawtable">${rr.map(r=>`<div><b>${r.num?'#'+r.num:'—'}　${r.dir} ${range(cfg,r.id)}</b>　报文起址 ${frameInfo(p,r).start}　共 ${frameInfo(p,r).count} 字　字段地址 ${r.n-cfg.base}　FC${r.fc}　${r.words?.map(n=>'0x'+n.toString(16).toUpperCase().padStart(4,'0')).join('　')||'—'}</div>`).join('')}</div><p class="tiny">同一事务号的多个字段属于一组。03 读保持寄存器，06 写单字，16 写多字。06 应答返回地址和值，16 应答返回起址及字数，非独立回读。</p></details></div></section></div>`
}
function logScreen(){
 let io=logPane==='io';
 return `<div class="between flow bar"><div class="row tabs">${btn('io','Modbus 读写',io?'on':'')}${btn('events','操作记录',!io?'on':'')}</div>${io?`<div class="row flow iofilters"><input id="query" type="search" aria-label="查找 IP、寄存器、请求号" placeholder="查 Modbus IP、寄存器、请求号" value="${esc(query)}"><select id="iofilter" aria-label="读写方向">${[['business','业务请求'],['all','全部含轮询'],['读','只看读取'],['写','只看写入'],['err','异常 / 未写']].map(([k,t])=>`<option value="${k}" ${filter===k?'selected':''}>${t}</option>`).join('')}</select>${btn('csv','导出本页')}${btn('readNow','读值','flat')}</div>`:'<span class="tiny">选择一笔操作查看原始决定及对应的通信。</span>'}</div>
 ${io?`<div id="ioContent">${ioContent()}</div>`:records()}`
}

function downloadCSV(){
 let data=[['请求号','发起时间','动作时间','应答或结束时间','Modbus Server IP','Modbus 端口','站号','配置的 AGV IP','AGV 端口','版本','运行模式','发起来源','数据摘要','方向','字段','配置起址','配置末址','协议起址','事务字数','字段协议地址','字序','事务号','功能码','原始字0','原始字1','业务含义','结果','说明']];
 for(let p of selectedIO()){let c=p.cfg;for(let r of entries(p))data.push([p.ref,p.ts,r.when,r.done,c.host,c.port,c.unit,c.src,c.srcPort,p.ver,c.source,p.source,p.summary||'',r.dir,classes[r.id][1],r.n,r.n+r.w-1,frameInfo(p,r).start,frameInfo(p,r).count,r.n-c.base,c.order,r.num??'',r.fc,r.words?.[0]??'',r.words?.[1]??'',r.msg,r.result,p.info])}
 if(data.length<2){tip='当前没有可导出的匹配项。';return}
 let text=data.map(row=>row.map(x=>'"'+String(x).replaceAll('"','""')+'"').join(',')).join('\r\n');
 let a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\ufeff',text],{type:'text/csv;charset=utf-8'}));a.download='B2-PLC读写-'+when().replace(/\D/g,'')+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);tip='已生成 '+(data.length-1)+' 条筛选明细。'
}



function records(){
 const l=s.logs.find(x=>x.n===focusLog)||s.logs[0];
 if(!l)return `<section class="panel pad">本页没有操作记录。${btn('events','查看全部操作')}</section>`;
 return `<div class="panes"><section class="panel pad detail"><div class="between"><h2>操作与回传记录</h2>${eventRef?btn('events','全部操作'):chip('本机存档','gray')}</div><div class="scroll">${s.logs.map(o=>`<button class="log ${l===o?'selected':''}" data-do="record-${o.n}"><span class="tiny code">${esc(o.time.slice(11))}</span><span class="grow"><b>${esc(o.title)}</b><span class="tiny">${o.time.slice(0,10)} · V${o.ver}　${esc(o.ref)}</span></span><span>›</span></button>`).join('')}</div></section>
 <section class="panel pad detail"><div class="between"><h2>${esc(l.title)}</h2>${chip('#'+l.n,'gray')}</div><p>${esc(l.detail)}</p>
 <dl class="kv"><dt>发生时间</dt><dd>${l.time}</dd><dt>操作权</dt><dd>${{auto:'自动',hand:'人工接管',stop:'已停发'}[l.mode]}</dd><dt>参数版本</dt><dd>V${l.ver}</dd><dt>关联请求</dt><dd>${l.ref||'—'}</dd></dl>
 <div class="btns">${l.ref?btn('trace-'+l.ref,'本单 PLC 读写','main'):''}${l.meta?.sample?btn('sample-'+l.ref,'导出原始观测'):''}${l.meta?.archive?.request?btn('archive-'+l.meta.archive.request,'下载示教存档'):''}${l.meta?.chosen?btn('from-'+l.n,'接管并带入草稿'):''}</div>
 ${l.meta?`<details><summary>查看当时数据</summary><pre>${esc(JSON.stringify(l.meta,null,2))}</pre></details>`:''}</section></div>`
}
document.title+=' · '+location.port;
const key=document.querySelector('meta[name=key]').content;
let historyRequest=0,historyArgs='',busy=false,typing=null,down=false,closeUI=false;
function notice(t,error=false){
 clearTimeout(tipTimer);$('msg').textContent=t;$('alerts').textContent=t;$('alerts').className=error?'err':'';
 if(!error)tipTimer=setTimeout(()=>$('alerts').textContent='',3200)
}
async function api(path,body){
 let r;
 try{r=await fetch(path,{...(body?{method:'POST',headers:{'Content-Type':'application/json','X-B2':key},body:JSON.stringify(body)}:{}),signal:AbortSignal.timeout(4800)})}
 catch(e){throw Error('后台未连接，控制未送达。可在托盘或运行包内使用「立即停发」。')}
 let d=await r.json();if(!r.ok)throw Error(d.error||'后台会话已变化，请重新打开窗口');return d
}
const command=(action,arg)=>api('/command',{action,arg});
function renderHistory(){
 let rows=logPane==='io'?s.traffic:s.logs;
 return logScreen()+`<div class="row flow" style="margin:14px 0">${btn('refresh','刷新记录','flat','retry')}${pageNo?btn('prevPage','上一页'):''}<span class="tiny">第 ${pageNo+1} 页 · 每页最多 40 笔 · 点击刷新查看新增记录</span>${rows.length===40?btn('nextPage','下一页'):''}</div>`
}
async function historyPage(keep=false){
 const id=++historyRequest;
 let args=new URLSearchParams({page:pageNo,q:query,dir:filter,ref:eventRef}).toString();
 let io=logPane==='io',data=await api((io?'/traffic?':'/events?')+args);
 if(id!==historyRequest||page!=='logs')return;
 historyArgs=args;
 if(io)s.traffic=data;else s.logs=data;
 let focus=keep&&document.activeElement?.id==='query',pos=focus?$('query').selectionStart:0;
 $('view').innerHTML=renderHistory();
 if(focus){$('query').focus({preventScroll:true});$('query').setSelectionRange(pos,pos)}
}
function draw(){
 head();
 $('view').innerHTML=page==='logs'?renderHistory():page==='settings'?settings():page==='explain'?why():`<div class="work">${plot()}<div class="readout">${auto()?decision():manual()}${transfer()}</div></div>`;
 $('lab').innerHTML=!offline()||page!=='home'?'':`<div class="tools"><span class="toolTitle">${icon('lab')} 场景演练</span>${[['abc','三只桶'],['bc','移走 A'],['c','仅侧方 C'],['empty','空场']].map(([f,t])=>btn('scene-'+f,t,s.scene===f?'sel':'')).join('')}<i class="vline"></i>${btn('radar',s.radar?'雷达断流':'恢复雷达',s.radar?'':'gold')}${btn('plc',s.plc?'PLC 断开':'恢复 PLC',s.plc?'':'gold')}${btn('trigger','触发 '+s.cfg.trig,'','bolt')}${btn('advanced',advanced?'收起演练 ▴':'更多演练 ▾','help')}</div>
 ${advanced?`<div class="tools secondary">${btn('startupHigh','触发启动已高')}${btn('teach','示教请求 '+s.cfg.teach)}<span class="tiny">所有读写均为模拟。进入现场模式后自动关闭演练。</span></div>`:''}`;
 $('system').innerHTML=`<span class="tiny">${offline()?'离线模拟 · 不连接 AGV 和 Modbus Server':`AGV 激光 ${s.cfg.src}:${s.cfg.srcPort}　${s.devices.map(d=>esc(d.name)+' '+d.count+' 点').join('　')}　时差 ${s.skew} ms　${s.ageMs??'—'} ms 帧龄`}</span><div class="row">${btn('hide','隐藏窗口','small flat')}${btn('exit','停止定位并退出','small')}</div>`;
 document.documentElement.style.setProperty('--headerHeight',document.querySelector('header').offsetHeight+'px')
}
let revision=0,editingRev=0;
async function refresh(force=false){
 if(closeUI)return;
 let id=++revision,raw=await api('/state');
 if(id!==revision)return;
 let prev=s;
 points=raw.items.map(p=>({...p,rawZ:p.z,z:+p.z.toFixed(1),x:+p.x.toFixed(1),a:p.a.toFixed(2)}));
 s={...raw,logs:prev?.logs||[],traffic:prev?.traffic||[]};
 if(s.draft&&!s.draft.none){
   s.draft={...s.draft,z:+s.draft.z.toFixed(2),a:+s.draft.a.toFixed(4)};
   if(s.draft.origin?.f&&s.draft.origin.f!==s.frame)s.draft.old=true
 }
 if(offlineLost){offlineLost=false;notice('后台已恢复，操作权以当前显示为准')}
 if(!prev||prev.control!==s.control||prev.ver!==s.ver){editingValue=null;changedDraft=false;force=true}
 if(!force&&(down||working))return;
 if(!force&&(page==='settings'||page==='logs'||changedDraft||document.activeElement?.closest('.manualInput'))){head();return}
 if(!force&&offline()&&JSON.stringify(s)===JSON.stringify(prev)){if($('time'))$('time').textContent=clock();return}
 draw()
}
const readDraft=()=>({z:$('distance').value,d:$('direction').value,a:$('angle').value});
function draftCommand(){
 let value=readDraft();
 if(!String(value.z).trim()||!String(value.a).trim())throw Error('请填写前向距离和角度');
 return value
}
async function execute(id){
 if(!s)return;
 if(id.startsWith('connect-')||id.startsWith('disconnect-')){
   const connect=id.startsWith('connect-'),device=id.split('-')[1];
   if(connect&&edit&&validate(edit).changes.length){
      if(edit.source!=='test')throw Error('地址或工作方式有修改，请先保存并应用。');
      if(editingRev!==s.ver)throw Error('参数已在其他窗口更改，请重新载入。');
      if(validate(edit).err.length)throw Error(validate(edit).err.join('。'));
      await command('config',{cfg:edit,ver:s.ver});edit=null;await refresh(true);editingRev=s.ver;
   }
   await command('connection',{device,connect,ver:s.ver});
   await refresh(true);
   const label=device==='agv'?'AGV 激光':'Modbus Server';
   notice((offline()?'模拟 · ':'')+label+'　'+(connect?linkLabel(device):'已断开'));return
 }
 if(id==='send'&&changedDraft)clearTimeout(typing);
 let arg,act=id,wait=false,msg='';
 if(['control','stop','abort','return'].includes(id)){
   const val=changedDraft&&$('distance')?readDraft():null;
   if(id==='return'||auto()){changedDraft=false;editingValue=null}
   if(id==='return'&&val){try{await command('draft',val)}catch{}}
   await command(id);if(id!=='return'&&val){try{await command('draft',val)}catch{}}
   await refresh(true);
   notice({control:'已人工接管，F2 不会交回自动',stop:'已停发，已提交的字无法撤回',abort:'已取消未发部分',return:testMode()?'仍为单独测试，不自动回传':'已交回自动，等待新请求'}[id]);return
 }
 if(['home','settings','explain'].includes(id)){if(changedDraft&&$('distance')){await command('draft',draftCommand());changedDraft=false;await refresh(true)}page=id;if(page==='settings')settingsPane='net';if(page==='settings'&&!edit){edit={...s.cfg};editingRev=s.ver}draw();scrollTo(0,0);return}
 if(['logs','io','events','refresh','prevPage','nextPage','clearFilters'].includes(id)||/^(linkEvent|trace)-/.test(id)){
   if(['refresh','prevPage','nextPage'].includes(id))pageNo=Math.max(0,pageNo+(id==='prevPage'?-1:id==='nextPage'?1:0))
   else{
    pageNo=0;focusLog=null;eventRef=id.startsWith('linkEvent-')?id.slice(10):'';
    if(id==='events'||eventRef){page='logs';logPane='events'}else{openIO();if(id==='clearFilters')filter='all';if(id.startsWith('trace-')){query=id.slice(6);filter='all'}}
   }
   draw();await historyPage();scrollTo(0,0);return
 }
 if(id.startsWith('batch-')||id.startsWith('record-')){
   let el=document.querySelector('.batches,.scroll'),pos=el?.scrollTop||0;
   if(id.startsWith('batch-'))ioFocus=id.slice(6);else focusLog=+id.slice(7);
   $('view').innerHTML=renderHistory();el=document.querySelector('.batches,.scroll');if(el)el.scrollTop=pos;
   return
 }
 if(id==='csv'){
    let data=[...selectedIO()];
    if(!data.length)throw Error('当前没有可导出的通信明细');
    downloadCSV();return
 }
 if(id.startsWith('archive-')){location.href='/archive?ref='+encodeURIComponent(id.slice(8));return}
 if(id.startsWith('sample-')){location.href='/sample?ref='+encodeURIComponent(id.slice(7));return}
 if(id==='backup'){location.href='/backup';return}
 if(id==='import'){$('configFile').click();return}
 if(id==='hide'){window.close();setTimeout(()=>notice('可关闭当前窗口。后台继续运行，双击托盘图标可恢复。'),200);return}
 if(id==='exit'){
   if(!confirm('停止定位并退出后台？下次启动保留停发。仅隐藏请点取消后选「隐藏窗口」。'))return;
   await command('exit');closeUI=true;document.body.innerHTML='<main class="wrap"><h2>已停发，后台正在退出。可关闭窗口。</h2></main>';window.close();return
 }
 if(['netTab','plcTab','workTab','legacyTab'].includes(id)){settingsPane=id.replace('Tab','');draw();return}
 if(id==='cfgUndo'){if(!s.prev)throw Error('没有可回退的参数版本');edit={...s.prev};editingRev=s.ver;draw();notice('已带入上一版，保存后生效');return}
 if(id==='cfgDefault'){edit=settingsPane==='plc'?{...edit,...plcDefaults}:{...s.cfg};editingRev=s.ver;draw();return}
 if(id==='cfgSave'||id==='allowOverlap'){
   if(editingRev!==s.ver){edit={...s.cfg};editingRev=s.ver;draw();throw Error('另一窗口更新了参数，已加载当前值，请重新核对')}
   const v=validate(edit);
   if(v.err.length&&!(id==='allowOverlap'&&v.err.every(t=>t.includes('重叠')))){cfgFeedback();throw Error(v.err.join('。'))}
   await command('config',{cfg:edit,ver:s.ver});edit=null;saveNote='';await refresh(true);editingRev=s.ver;
   notice('已保存并应用 V'+s.ver+'　AGV '+agvEndpoint(s.cfg)+'　Modbus '+endpt(s.cfg));return
 }
 if(id==='more'||id==='advanced'){if(id==='more')more=!more;else advanced=!advanced;draw();return}
 if(id.startsWith('point-')){if(auto()){page='explain';draw();return}id='pick-'+id.slice(6)}
 if(id.startsWith('pick-')||id==='edit'||id==='empty'||id.startsWith('from-')){
   let val=s.draft&&!s.draft.none?s.draft:best(),f=s.frame;
   if(id.startsWith('from-'))val=s.logs.find(l=>l.n===+id.slice(5)).meta.chosen;
   if(auto())await command('control');
   arg=id.startsWith('pick-')?{pick:id.slice(5),frame:f}:id==='empty'||val?.none?{none:true}:{z:val?.z??0,a:val?.a??0,d:val?.d??'右偏'};
   act='draft';changedDraft=false;page='home'
 }else if(id.startsWith('scene-'))act=id.slice(6);
 else if(id==='send'){
   if(busy)return;busy=true;setTimeout(()=>busy=false,850);
   arg={ver:s.ver,value:changedDraft?draftCommand():null};changedDraft=false;msg='已提交单次请求，请看本单写入结果。'
 }else if(id==='discard')changedDraft=false;
 await command(act,arg);
 if(['send','readNow','trigger','teach','teachAck','highTake','startupHigh','fall','teachFall'].includes(id))await new Promise(resolve=>setTimeout(resolve,100));
 await refresh(true);
 if(page==='logs')await historyPage();
 if(id==='edit'){$('distance')?.focus();$('distance')?.select()}
 if(id==='readNow'&&page==='settings')msg='已请求读取当前 Modbus 触发值，结果可查「读写记录」。';
 if(id==='measure'&&page==='settings')msg=offline()?'已重新采集模拟数据。':'已请求重新采集 AGV 激光数据。';
 if(msg)notice(msg)
}
async function run(id){
 working++;
 try{await execute(id)}
 catch(e){notice(e.message,true)}
 finally{working--}
}
document.addEventListener('keydown',e=>{
 if(e.key==='F2'){e.preventDefault();run('control')}
 else if(e.key==='Enter'&&e.target.matches('g[data-do]'))run(e.target.dataset.do)
});
document.addEventListener('pointerdown',()=>down=true);
for(let type of ['pointerup','pointercancel','blur'])window.addEventListener(type,()=>down=false);
document.addEventListener('click',e=>{let b=e.target.closest('[data-do]');if(b)run(b.dataset.do)});
document.addEventListener('input',e=>{
 let t=e.target,k=t.dataset.cfg;
 if(k){edit[k]=t.type==='checkbox'?t.checked:t.value;saveNote='';cfgFeedback()}
 if(t.closest('.manualInput')){
    changedDraft=true;
    if(t.id==='direction'&&t.value==='正前')$('angle').value='0';
    let v=readDraft();$('advice').textContent='人工修改中，请核对方向、距离和角度。';
    clearTimeout(typing);typing=setTimeout(async()=>{
      if(!changedDraft||auto())return;
      try{await command('draft',v);$('advice').textContent='人工草稿已在本机保存，尚未发送。'}catch(e){if($('advice'))$('advice').textContent=e.message}
    },230)
 }
 if(t.id==='query'){query=t.value;pageNo=0;ioFocus=null;clearTimeout(typing);typing=setTimeout(()=>historyPage(true).catch(e=>notice(e.message,true)),220)}
});
document.addEventListener('change',async e=>{
 let t=e.target;
 if(t.id==='iofilter'){filter=t.value;pageNo=0;historyPage().catch(e=>notice(e.message,true))}
 if(t.id==='configFile'&&t.files[0]){
   try{let c=JSON.parse(await t.files[0].text()).cfg;if(!c||!c.host)throw Error('缺少 PLC 设置');const legacy='distMode' in c||c.teachMode==='manual';
    if(c.teachMode==='manual')c.teachMode='archive';
    edit={...s.cfg,...Object.fromEntries(Object.entries(c).filter(([k])=>Object.prototype.hasOwnProperty.call(s.cfg,k)))};
    editingRev=s.ver;draw();notice(legacy?'旧版草稿已载入。中心距离将写入，请核对示教模式与低置信开关。':'参数载入草稿，尚未应用')}
   catch(e){notice('参数文件无效，'+e.message,true)}
 }
});
async function tick(){
 if(!working&&!down&&!closeUI){
  try{await refresh()}
  catch(e){offlineLost=true;notice(e.message,true);$('status').innerHTML='<b class="attention">后台未连接，画面已过期，控制未送达。</b>'}
 }
 if(!closeUI)setTimeout(tick,520)
}
tick()

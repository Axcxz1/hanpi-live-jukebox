const {ref,reactive,computed,watch,createApp}=Vue
createApp({setup(){
  const {stream,api}=Juke, tabs=['播放工作台','接歌规则','模拟与历史','OBS 挂件','连接设置']
  const tab=ref(tabs[0]), online=ref(false), s=ref({}), r=reactive({}), f=ref({}), cfg=ref({}), results=ref([]), query=ref(''), toast=ref(''), preview=ref(), qrimg=ref(''),qrmsg=ref('')
  const bk=ref('keyword'),bv=ref(''),sim=reactive({kind:'danmaku',uid:'1001',nickname:'听众',text:'点歌 起风了',amount:'10',guard_level:0,fans_medal_level:0,gift_name:'',blind_gift_name:'',blind_output_amount:'',is_moderator:false})
  const numbers={medal:'最低粉丝牌等级',capacity:'待播上限',per_user:'单人上限',cooldown:'个人冷却（秒）',max_seconds:'最长歌曲（秒）',recent_minutes:'歌曲冷却（分钟）',priority_yuan:'插队金额（元）',skip_yuan:'切歌金额（元）',voucher_minutes:'插队券有效期（分钟）'}
  const checks={moderators:'房管弹幕控制',exempt_guard:'大航海免冷却',exempt_mod:'房管免冷却',blind_output:'按盲盒开出价值计价',protect:'保护优先插播'}
  const kinds={keyword:'歌名关键词',artist:'歌手',song:'歌曲 ID',uid:'观众 UID'},credentials={app_id:'App ID',access_key_id:'Access Key ID',access_key_secret:'Access Key Secret',identity_code:'主播身份码'}
  const styleKeys={font:'字号',rows:'可见行数',radius:'圆角'},limits={font:[12,42],rows:[1,15],radius:[0,45]}
  let timer,qrTimer
  const shuttingDown=ref(false),shutDown=ref(false),shutdownError=ref('')
  function onBeforeUnload(event){
    if(shutDown.value||!s.value.rules)return
    event.preventDefault()
    event.returnValue=''
  }
  function releaseConsole(){
    window.removeEventListener('beforeunload',onBeforeUnload)
    stopStream()
    clearInterval(qrTimer)
    clearTimeout(timer)
    resetSeek()
  }
  function finishShutdown(){
    if(shutDown.value)return
    shutDown.value=true
    online.value=false
    shutdownError.value=''
    releaseConsole()
    document.title=(s.value.rehearsal?'离线彩排':'憨批点歌机')+'已关闭'
  }
  async function shutdownServer(){
    if(shuttingDown.value||shutDown.value||!s.value.rules||!s.value.instance_id)return
    shuttingDown.value=true
    shutdownError.value=''
    try{
      const result=await api('admin/shutdown',{instance_id:s.value.instance_id},{keepalive:true})
      if(result.ok!==true)throw Error('未收到停机确认')
      finishShutdown()
    }catch(e){
      if(!shutDown.value)shutdownError.value='关闭失败，请重试。'+e.message
    }finally{shuttingDown.value=false}
  }
  const sending=ref(false)
  async function simulate(){
    const target=s.value.player
    if(sending.value||!online.value||!target)return
    if(target==='netease'&&!confirm('这次模拟事件会进入正式队列，可能改变网易云的实际播放。确认发送？'))return
    sending.value=true
    try{await post('simulate',{...sim,target_player:target})}
    finally{sending.value=false}
  }
  function tip(x){toast.value=x;clearTimeout(timer);timer=setTimeout(()=>toast.value='',3500)}
  // Keep the thumb under the pointer while live snapshots keep arriving.
  const draftMs=ref(null),pendingMs=ref(null)
  const seekMax=computed(()=>Math.max(0,Math.floor(((s.value.track?.duration||0)-1)/1000)*1000))
  const canSeek=computed(()=>!!(online.value&&s.value.seek_id&&seekMax.value))
  const shownMs=computed(()=>draftMs.value??pendingMs.value??Math.min(seekMax.value,Math.floor((s.value.progress||0)/1000)*1000))
  let seekSerial=0
  function previewSeek(e){
    if(canSeek.value&&e.target.dataset.seekId===s.value.seek_id)draftMs.value=e.target.valueAsNumber
  }
  function resetSeek(){
    seekSerial++
    draftMs.value=pendingMs.value=null
  }
  async function commitSeek(e){
    if(!canSeek.value||draftMs.value===null||e.target.dataset.seekId!==s.value.seek_id)return
    const position_ms=draftMs.value
    draftMs.value=null
    if(position_ms===shownMs.value)return
    const serial=++seekSerial
    pendingMs.value=position_ms
    try{
      await api('admin/seek',{seek_id:s.value.seek_id,position_ms})
      // Release the preview when the player reports the new time, even if paused.
      if(serial===seekSerial&&pendingMs.value!==null)setTimeout(()=>{
        if(serial===seekSerial&&pendingMs.value!==null){
          pendingMs.value=null
          tip('播放器未确认跳转，已显示实际进度')
        }
      },2400)
    }catch(err){
      if(serial===seekSerial){pendingMs.value=null;tip(err.message)}
    }
  }
  async function run(fn){try{return await fn()}catch(e){tip(e.message)}}
  async function post(url,body){return run(async()=>{let d=await api('admin/'+url,body);tip(d.message||'已更新');return d})}
  function act(op,id=0,value='',kind=''){return post('action',{op,id,value,kind})}
  function clear(){if(confirm('清空全部待播歌曲？'))act('clear')}
  function restart(){if(confirm('这会中断当前播放，确认正常退出并重启网易云？'))act('restart',0,cfg.value.cloudmusic)}
  function block(kind,value){if(confirm('将 '+value+' 加入黑名单？'))act('block',0,String(value),kind);bv.value=''}
  function save(patch){return post('rules',patch)}
  function search(){run(async()=>{
    const player=s.value.player
    const items=await api('admin/search?q='+encodeURIComponent(query.value))
    if(s.value.player!==player)return
    results.value=items
    if(!items.length)tip('未找到歌曲')
  })}
  async function add(id){if(await act('add',id))results.value=[]}
  async function load(){await run(async()=>{const d=cfg.value=await api('admin/setup');f.value={adapter:d.adapter,app_id:d.app_id,room_id:d.room_id}})}
  async function sync(k){
    const path=k==='migrate'?prompt('旧版排队机 config.json 的完整路径，留空使用相邻 live-queue 目录',''):''
    if(path!==null&&await post(k,path?{path}:{}))await load()
  }
  async function setup(){if(await post('setup',f.value)){await load();qrimg.value='';qrmsg.value=''}}
  function qr(){run(async()=>{
    clearInterval(qrTimer)
    const d=await api('admin/qr?room_id='+encodeURIComponent(f.value.room_id||''),{})
    if(shutDown.value)return
    qrimg.value=d.image;qrmsg.value='请用 B 站客户端扫码'
    qrTimer=setInterval(async()=>{try{
      const x=await api('admin/qr?id='+encodeURIComponent(d.id))
      if(x.status==='confirmed'){clearInterval(qrTimer);f.value.qr_id=d.id;qrmsg.value='确认成功，请保存';qrimg.value=''}
      if(x.status==='expired'){clearInterval(qrTimer);qrmsg.value='已过期，请重试'}
    }catch(e){clearInterval(qrTimer);tip(e.message)}},2000)
  })}
  const copy=url=>run(async()=>{await navigator.clipboard.writeText(url);tip('已复制，只读链接请勿公开')})
  const stylePatch=()=>({theme:r.theme,font:r.font,rows:r.rows,radius:r.radius})
  const rulePatch=()=>Object.fromEntries(Object.entries(r).filter(([k])=>!(k in stylePatch())&&k!=='accepting'))
  function updatePreview(){preview.value?.contentWindow.postMessage(stylePatch(),location.origin)}
  watch(stylePatch,updatePreview)
  const stopStream=stream(data=>{
    if(data.seek_id!==s.value.seek_id)resetSeek()
    else if(pendingMs.value!==null&&Math.abs(data.progress-pendingMs.value)<1200)pendingMs.value=null
    if(data.player!==s.value.player||data.instance_id!==s.value.instance_id){
      Object.assign(r,data.rules)
      results.value=[]
      document.title=data.rehearsal?'离线彩排 · 憨批点歌机':'憨批点歌机 · 播放工作台'
    }
    s.value=data
  },v=>{online.value=v;if(!v)resetSeek()},finishShutdown)
  window.addEventListener('beforeunload',onBeforeUnload)
  Vue.onUnmounted(releaseConsole)
  load()
  return {...Juke,tab,tabs,s,r,online,cfg,results,query,toast,act,search,clear,block,add,save,sim,simulate,sending,bk,bv,checks,numbers,kinds,credentials,styleKeys,limits,stylePatch,rulePatch,updatePreview,preview,copy,f,qr,qrimg,qrmsg,sync,setup,restart,
    draftMs,pendingMs,seekMax,canSeek,shownMs,previewSeek,commitSeek,
    shuttingDown,shutDown,shutdownError,shutdownServer}
}}).mount('#app')

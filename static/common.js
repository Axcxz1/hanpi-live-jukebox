(function (root) {
  const token=()=>new URLSearchParams(location.hash.slice(1)).get('token')||new URLSearchParams(location.search).get('token')||''
  const time=ms=>String(Math.floor(Math.max(0,ms)/60000)).padStart(2,'0')+':'+String(Math.floor(Math.max(0,ms)/1000)%60).padStart(2,'0')
  const progress=(ms,total)=>total>0?Math.min(100,Math.max(0,100*ms/total)):0
  const scroll=(n,rows,height)=>({distance:Math.max(0,n-rows)*height,duration:Math.max(4,(n-rows)*2.7)})
  const cover=url=>/^https?:\/\/[\w.-]+\.music\.126\.net\//i.test(url||'')?url.replace(/^http:/,'https:'):''
  async function api(path,body,{keepalive=false}={}) {
    let res
    try{
      res=await fetch('/api/'+path,{method:body===undefined?'GET':'POST',keepalive,
        headers:{Authorization:'Bearer '+token(),'Content-Type':'application/json'},body:JSON.stringify(body)})
    }catch{throw Error('未收到点歌机响应，请检查点歌机是否仍在运行')}
    const data=await res.json().catch(()=>({}))
    if(!res.ok){
      if(res.status===401)throw Error('点歌机管理链接无效，请双击启动脚本重新打开管理页')
      if(typeof data?.detail==='string'&&data.detail)throw Error(data.detail)
      if(res.status===403)throw Error('请求来源未通过校验，请从点歌机启动脚本打开管理页')
      throw Error('点歌机请求失败（'+res.status+'），请查看 live-jukebox.log')
    }
    return data
  }
  function stream(update,connected,onShutdown){
    let delay=800,ws,retry,stopped=false
    function stop(){
      if(stopped)return
      stopped=true
      clearTimeout(retry)
      if(ws.readyState<2)ws.close()
    }
    function open(){
      if(stopped)return
      ws=new WebSocket('ws://'+location.host+'/ws')
      ws.onopen=()=>{if(!stopped)ws.send(token())}
      ws.onmessage=e=>{
        if(stopped)return
        delay=800
        connected(true)
        update(JSON.parse(e.data))
      }
      ws.onclose=e=>{
        if(stopped)return
        connected(false)
        // Admin tabs can be closed after an explicit stop. OBS waits for the next launch.
        if(onShutdown&&e.code===1001&&e.reason==='jukebox-shutdown'){
          stop()
          onShutdown()
        }else if(e.code!==1008){
          retry=setTimeout(open,delay)
          delay=Math.min(8000,delay*1.7)
        }
      }
    }
    open()
    return stop
  }
  root.Juke={time,progress,scroll,api,stream,cover}
  if(typeof module!=='undefined') module.exports=root.Juke
})(globalThis)

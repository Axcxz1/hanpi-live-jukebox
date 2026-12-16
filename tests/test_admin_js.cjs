const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const vm=require('node:vm')

function setup(onRequest){
  let ui,receive,connected,stopped,dispose,confirmations=0,stops=0
  const calls=[],listeners=new Map()
  const ctx={
    Vue:{
      ref:value=>({value}),computed:fn=>({get value(){return fn()}}),reactive:x=>x,watch(){},
      onUnmounted(fn){dispose=fn},
      createApp:app=>({mount(){ui=app.setup()}})
    },
    Juke:{
      stream(update,online,onShutdown){
        receive=update;connected=online;stopped=onShutdown;online(true)
        return ()=>{stops++}
      },
      async api(url,body,options){
        if(url==='admin/setup')return {adapter:'mock'}
        calls.push({url,body,options})
        return onRequest?onRequest(url,body):{ok:true}
      }
    },
    window:{
      addEventListener:(type,fn)=>listeners.set(type,fn),
      removeEventListener(type,fn){if(listeners.get(type)===fn)listeners.delete(type)}
    },
    confirm(){confirmations++;return false},
    document:{},setTimeout(){},clearTimeout(){},clearInterval(){}
  }
  vm.runInNewContext(readFileSync(require.resolve('../static/admin.js'),'utf8'),ctx)
  function wouldPrompt(){
    const event={preventDefault(){this.prevented=true}}
    listeners.get('beforeunload')?.(event)
    return !!event.prevented&&event.returnValue===''
  }
  return {ui,ctx,calls,receive,online:v=>connected(v),confirmations:()=>confirmations,
    wouldPrompt,stopped,dispose,listeners,stops:()=>stops}
}

const session={instance_id:'session-123',player:'mock',rules:{}}

test('workbench tabs distinguish the branded console from offline rehearsal',()=>{
  const page=setup()
  page.receive(session)
  assert.equal(page.ctx.document.title,'憨批点歌机 · 播放工作台')
  page.stopped()
  assert.equal(page.ctx.document.title,'憨批点歌机已关闭')
  const rehearsal=setup()
  rehearsal.receive({...session,rehearsal:true})
  assert.equal(rehearsal.ctx.document.title,'离线彩排 · 憨批点歌机')
  rehearsal.dispose()
})

test('closing the page warns but never sends a shutdown, including while disconnected',()=>{
  const page=setup()
  page.receive(session)
  assert.ok(page.wouldPrompt())
  page.online(false)
  assert.ok(page.wouldPrompt())
  assert.equal(page.calls.length,0)
  page.dispose()
  assert.equal(page.listeners.size,0)
  assert.equal(page.stops(),1)
})

test('only one shutdown request is sent, and the warning stays until confirmation',async()=>{
  let done
  const page=setup(()=>new Promise(resolve=>{done=resolve}))
  page.receive(session)
  const pending=page.ui.shutdownServer()
  await page.ui.shutdownServer()
  assert.ok(page.ui.shuttingDown.value)
  assert.equal(page.calls.length,1)
  assert.equal(page.calls[0].url,'admin/shutdown')
  assert.equal(page.calls[0].body.instance_id,session.instance_id)
  assert.equal(page.calls[0].options.keepalive,true)
  assert.ok(page.wouldPrompt())
  done({ok:true})
  await pending
  await page.ui.shutdownServer()
  assert.equal(page.calls.length,1)
  assert.equal(page.stops(),1)
  assert.equal(page.ui.shutDown.value,true)
  assert.equal(page.ui.online.value,false)
  assert.equal(page.listeners.size,0)
  assert.equal(page.wouldPrompt(),false)
})

test('failed stop keeps the warning and supports retry',async()=>{
  let attempts=0
  const page=setup(()=>{
    attempts++
    if(attempts===1)throw Error('请检查连接')
    return {ok:attempts===3}
  })
  page.receive(session)
  for(let i=0;i<2;i++){
    await page.ui.shutdownServer()
    assert.ok(page.wouldPrompt())
    assert.equal(page.ui.shuttingDown.value,false)
    assert.equal(page.stops(),0)
    assert.match(page.ui.shutdownError.value,/关闭失败/)
  }
  await page.ui.shutdownServer()
  assert.equal(page.wouldPrompt(),false)
  assert.equal(page.ui.shutdownError.value,'')
})

test('explicit stop from another admin tab releases this tab without sending a second POST',()=>{
  const page=setup()
  page.receive({...session,rehearsal:true})
  page.stopped()
  assert.equal(page.ui.shutDown.value,true)
  assert.equal(page.wouldPrompt(),false)
  assert.equal(page.calls.length,0)
  assert.equal(page.ctx.document.title,'离线彩排已关闭')
})

test('cancelled real event never posts, confirmed event carries the selected target',async()=>{
  const {ui,ctx,calls,receive,confirmations}=setup()
  receive({player:'netease',rules:{}})
  await ui.simulate()
  assert.equal(confirmations(),1)
  assert.equal(calls.length,0)
  ctx.confirm=()=>true
  await Promise.all([ui.simulate(),ui.simulate()])
  assert.equal(calls.length,1)
  assert.equal(calls[0].url,'admin/simulate')
  assert.equal(calls[0].body.target_player,'netease')
})

test('rehearsal is labelled, sends only to mock, and respects disconnects',async()=>{
  const {ui,ctx,calls,receive,confirmations}=setup()
  receive({player:'mock',rehearsal:true,rules:{}})
  assert.match(ctx.document.title,/离线彩排/)
  await ui.simulate()
  ui.online.value=false
  await ui.simulate()
  assert.equal(calls.length,1)
  assert.equal(calls[0].body.target_player,'mock')
  assert.equal(confirmations(),0)
})

test('switching players clears old search results and reloads rules without overwriting edits on ticks',()=>{
  const {ui,receive}=setup()
  receive({player:'mock',rules:{cooldown:10}})
  ui.r.cooldown=15
  ui.results.value=[{id:123}]
  receive({player:'mock',rules:{cooldown:10}})
  assert.equal(ui.r.cooldown,15)
  receive({player:'netease',rules:{cooldown:60}})
  assert.equal(ui.r.cooldown,60)
  assert.equal(ui.results.value.length,0)
})

const song={player:'mock',track:{id:101,duration:180000},seek_id:'a'.repeat(16),progress:7100,rules:{}}
function slide(ms,seekId=song.seek_id){
  return {target:{dataset:{seekId},valueAsNumber:ms}}
}

test('drag previews across live ticks, sends once on release, then follows actual progress',async()=>{
  const {ui,receive,calls}=setup()
  receive(song)
  assert.equal(ui.seekMax.value,179000)
  ui.previewSeek(slide(31000))
  receive({...song,progress:9000})
  ui.previewSeek(slide(100000))
  assert.equal(ui.shownMs.value,100000)
  assert.equal(calls.length,0)
  await ui.commitSeek(slide(100000))
  await ui.commitSeek(slide(100000))
  assert.equal(calls.length,1)
  assert.equal(calls[0].url,'admin/seek')
  assert.equal(calls[0].body.position_ms,100000)
  assert.equal(calls[0].body.seek_id,song.seek_id)
  receive({...song,progress:9400})
  assert.equal(ui.shownMs.value,100000)
  receive({...song,progress:100200})
  receive({...song,progress:101400})
  assert.equal(ui.shownMs.value,101000)
  ui.previewSeek(slide(0))
  await ui.commitSeek(slide(0))
  assert.equal(calls[1].body.position_ms,0)
})

test('a stale drag cannot move a new song or survive disconnect',async()=>{
  const {ui,receive,online,calls}=setup()
  receive(song)
  ui.previewSeek(slide(50000))
  receive({...song,seek_id:'b'.repeat(16),progress:0})
  ui.previewSeek(slide(52000))
  await ui.commitSeek(slide(52000))
  assert.equal(ui.shownMs.value,0)
  receive(song)
  ui.previewSeek(slide(60000))
  online(false)
  assert.equal(ui.canSeek.value,false)
  online(true)
  await ui.commitSeek(slide(60000))
  receive({...song,seek_id:undefined})
  assert.equal(ui.canSeek.value,false)
  assert.equal(calls.length,0)
})

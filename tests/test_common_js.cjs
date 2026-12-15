const {test}=require('node:test'),assert=require('node:assert/strict'),j=require('../static/common.js')
test('time',()=>{assert.equal(j.time(123000),'02:03');assert.equal(j.time(-2),'00:00')})
test('progress',()=>{assert.equal(j.progress(5,0),0);assert.equal(j.progress(20,10),100);assert.equal(j.progress(1,4),25)})
test('cover origin',()=>{assert.equal(j.cover('http://p3.music.126.net/a'),'https://p3.music.126.net/a');assert.equal(j.cover('https://p3.music.126.net.evil/a'),'')})
test('overflow only',()=>{assert.equal(j.scroll(2,3,20).distance,0);assert.equal(j.scroll(3,3,20).distance,0);assert.equal(j.scroll(7,3,20).distance,80)})

function connections(){
  const sockets=[],timers=new Set()
  const ctx={
    location:{host:'127.0.0.1'},
    WebSocket:class {
      constructor(){this.readyState=1;sockets.push(this)}
      close(){this.readyState=3}
    },
    setTimeout(fn){timers.add(fn);return fn},clearTimeout(fn){timers.delete(fn)}
  }
  require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve('../static/common.js'),'utf8'),ctx)
  return {sockets,timers,stream:cb=>ctx.Juke.stream(()=>{},()=>{},cb)}
}

test('stop cancels a pending reconnect and ignores late socket events',()=>{
  const {sockets,timers,stream}=connections()
  const stop=stream(()=>assert.fail('unexpected shutdown'))
  sockets[0].onclose({code:1006})
  assert.equal(timers.size,1)
  const retry=[...timers][0]
  stop()
  assert.equal(timers.size,0)
  retry()
  sockets[0].onclose({code:1001,reason:'jukebox-shutdown'})
  assert.equal(sockets.length,1)
})

test('only an explicit shutdown stops admin reconnects and OBS can reconnect',()=>{
  const {sockets,timers,stream}=connections()
  let count=0
  stream(()=>count++)
  stream()
  const event={code:1001,reason:'jukebox-shutdown'}
  sockets[0].onclose(event)
  assert.equal(count,1)
  assert.equal(timers.size,0)
  sockets[1].onclose(event)
  assert.equal(timers.size,1)
})

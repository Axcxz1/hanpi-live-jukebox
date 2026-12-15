const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const vm=require('node:vm')

function player(){
  const playing={curPlaying:{resourceId:'125'},curTrack:{id:125,dt:180000},playingState:1}
  const actions=[]
  const store={
    getState:()=>({playing,playingList:{curPlayingList:[]}}),
    dispatch:action=>actions.push(action)
  }
  const root={memoizedProps:{store}}
  const window={[Symbol.for('hanpi.jukebox.webpack.83304b1')]:()=>({})}
  const document={
    scripts:[{src:'/app.chunk.83304b1.js'}],
    getElementById:()=>({_reactRootContainer:{_internalRoot:{current:root}}})
  }
  const bridge=vm.runInNewContext(readFileSync(require.resolve('../player/bridge.js'),'utf8'),
    {location:{href:'orpheus://orpheus/pub/app.html'},document,window})
  return {playing,actions,seek:position_ms=>bridge('seek',{current:125,position_ms})}
}

test('desktop seek converts milliseconds to seconds without changing play mode or playlist',async()=>{
  const {actions,seek}=player()
  for(const ms of [90250,0]){
    assert.equal(await seek(ms),true)
    const action=actions.shift()
    assert.equal(action.type,'playing/setPlayingPosition')
    assert.equal(action.payload.duration,ms/1000)
    assert.equal(actions.length,0)
  }
})

test('desktop seek rejects invalid positions and native track changes before dispatch',async()=>{
  const {playing,actions,seek}=player()
  for(const ms of [-1,180000,180001,1.5,'5000',undefined])assert.equal(await seek(ms),false)
  playing.curPlaying.resourceId='126'
  assert.equal(await seek(5000),false)
  playing.curPlaying.resourceId='125'
  playing.curTrack={id:126,duration:123456}
  assert.equal(await seek(5000),false)
  playing.curTrack=null
  assert.equal(await seek(0),false)
  assert.equal(actions.length,0)
})

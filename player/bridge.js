// Observed on desktop 3.1.41.205564 (83304b1). Reject incompatible builds before any mutation.
(async function (op, arg) {
  if (location.href.split('?')[0] !== 'orpheus://orpheus/pub/app.html')
    throw Error('非网易云主页面')
  if (!Array.from(document.scripts).some(s => s.src.endsWith('/app.chunk.83304b1.js')))
    throw Error(document.readyState === 'complete' ? '客户端版本未验证' : '播放器未就绪')
  const root = document.getElementById('root')?._reactRootContainer?._internalRoot?.current
  if (!root) throw Error('播放器未就绪')
  const q = [root]
  let store
  for (let i=0; i<q.length && i<12000 && !store; i++) {
    const f=q[i], p=f.memoizedProps
    store=[p?.store,p?.value?.store,f.stateNode?.store].find(v=>v?.getState && v?.dispatch)
    if(f.child) q.push(f.child)
    if(f.sibling) q.push(f.sibling)
  }
  if (!store) throw Error('播放器未就绪')
  const cache=Symbol.for('hanpi.jukebox.webpack.83304b1')
  if (!window[cache]) {
    const key='hanpi_jukebox_'+Math.random().toString(36).slice(2)
    window[cache]=webpackJsonp.push([[],{[key]:(m,e,r)=>m.exports=r},[[key]]])
  }
  const r=window[cache], api=r(15), read=()=>store.getState(), send=(type,payload)=>store.dispatch({type,payload})
  const detail=async id=>(await api.ji({c:JSON.stringify([{id}]),trialMode:-1},
                          {formatOption:{uid:String(read().host.uid||'0')}}))[0]
  const track=t=>({
    id:Number(t.id),name:t.name,artist:(t.artists||t.ar||[]).map(a=>a.name).join(' / '),
    duration:t.duration||t.dt||0,cover:t.album?.picUrl||t.album?.cover||t.al?.picUrl||'',
    vip:t.fee===1,reason:(t.privilege?.status??t.privilege?.st)<0?'无版权或已下架':''
  })
  if(op==='search'){
    const resp=await api.Y({s:arg.query,type:1,limit:12,offset:0})
    return (resp.result?.songs||[]).map(track)
  }
  if(op==='detail'){
    const t=await detail(arg.id)
    if(!t||Number(t.id)!==arg.id) throw Error('找不到歌曲')
    const u=(await api.Bg({ids:[JSON.stringify(arg.id)],level:'standard',encodeType:'mp3',trialMode:-1})).data?.[0]
    // Audio URLs and session data never leave the application.
    return {track:track(t),fee:t.fee,code:u?.code,has_url:!!u?.url&&Number(u.id)===arg.id,
      trial:!!u?.freeTrialInfo,available_ms:u?.time||0}
  }
  const t=op==='insert'?await detail(arg.id):null
  const {playing:p,playingList:pl}=read()||{}
  if (!p || !Array.isArray(pl?.curPlayingList)) throw Error('播放器未就绪')
  const list=pl.curPlayingList, current=Number(p.curPlaying?.resourceId)||null
  const tag=x=>/^直播点歌·[a-f0-9]{32}$/.test(x.text)?x.text:''
  const ids=list.map(v=>Number(v.resourceId))
  if(op==='state'){
    const song=p.curTrack?track(p.curTrack):null
    if(song){song.id=current||song.id; song.cover=p.resourceCoverUrl||song.cover}
    return {track:song,progress:Math.round(r(109).b.getValue()*1000),playing:p.playingState===2,
      mode:p.playingMode,playlist:ids,entries:list.map(tag)}
  }
  if(op==='toggle') await send('playing/switchResumeOrPause',{triggerScene:'miniBar'})
  else if(op==='next') await send('playingList/jump2Track',{flag:1,type:'call',triggerScene:'miniBar'})
  else if(op==='exit') await send('app/exitApp',{})
  else if(op==='seek'){
    // The desktop client can advance independently between a snapshot and mouse-up.
    const duration=p.curTrack?.duration||p.curTrack?.dt||0
    if(!current||current!==arg.current||Number(p.curTrack?.id)!==current||
       !Number.isSafeInteger(arg.position_ms)||arg.position_ms<0||!(arg.position_ms<duration))
      return false
    await send('playing/setPlayingPosition',{duration:arg.position_ms/1000})
  }
  else {
    if(r(7).p!=='playingList'||!['playOrder','playCycle'].includes(p.playingMode) ||
       ids.some(id=>!Number.isSafeInteger(id)||id<=0)||new Set(ids).size!==ids.length)
      throw Error('请切换为普通在线歌单并使用列表循环或顺序播放')
    const idx=ids.indexOf(current), entry=list[ids.indexOf(arg.id)]
    if(op==='play'){
      if(!entry) throw Error('原曲已不在列表')
      await send('playing/setPlaying',{trackIn:entry,playingState:2,fromType:'call',triggerScene:'playingList'})
    } else {
      if(idx<0||current!==arg.current||JSON.stringify(ids)!==JSON.stringify(arg.playlist))
        throw Error('列表已变化')
      if(op==='insert'){
        if(entry||!t||Number(t.id)!==arg.id||ids.length>=r(7).g) throw Error('不能安全插入')
        await send('playingList/addItemToCurPlayingList',{trackList:[t],
          trackFrom:{resourceType:'track',scene:'search',fromInfo:{originalResourceType:'track',originalScene:'search'},text:arg.token},
          options:{clear:false,offset:idx,play:false},triggerAction:'nextPlay',triggerScene:'playingList',triggerTip:false})
      } else if(op==='remove'||op==='restore'){
        if(!entry||!tag(entry)||tag(entry)!==arg.token||arg.id===current) throw Error('临时条目标记不符')
        if(op==='remove') await send('playingList/removeItemFromCurPlayingListByIds',
          {removeIds:[{id:entry.id,resourceId:entry.resourceId}],triggerScene:'playingList'})
        else await send('playingList/replaceCurPlayingList',{list:list.filter(v=>v!==entry)})
      } else throw Error('操作未知')
    }
  }
  return true
})

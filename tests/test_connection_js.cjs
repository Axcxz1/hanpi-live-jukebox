const {test} = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const {readFileSync} = require('node:fs')

const common=readFileSync(require.resolve('../static/common.js'),'utf8')
const bridge=readFileSync(require.resolve('../player/bridge.js'),'utf8')

test('only 401 asks to reopen the management page',async()=>{
  const ctx={URLSearchParams, location:{hash:'#token=private-example',search:''}}
  vm.runInNewContext(common,ctx)
  for(const [status,detail,expected] of [
    [401,'需要管理令牌','管理链接无效'],[403,'','请求来源'],[403,'仅允许正式入口','仅允许正式入口'],
    [500,'','live-jukebox.log'],[500,'无法启动网易云','无法启动网易云'],
    [422,'请选择本机 cloudmusic.exe','请选择本机'],[0,'','未收到点歌机响应']
  ]){
    ctx.fetch=async()=>{
      if(!status)throw Error('private-example')
      return {ok:false,status,json:async()=>detail?{detail}:Promise.reject(Error('not JSON'))}
    }
    await assert.rejects(()=>ctx.Juke.api('admin/action',{op:'launch'}),
      e=>e.message.includes(expected)&&!e.message.includes('private-example')&&!e.message.includes('令牌'))
  }
  ctx.fetch=async()=>({ok:true,status:200,json:async()=>({ok:true,path_saved:false,message:'路径未保存'})})
  assert.equal((await ctx.Juke.api('admin/action',{op:'launch'})).message,'路径未保存')
})

test('loading and blocked builds stay distinguishable and never dispatch',async()=>{
  const location={href:'orpheus://orpheus/pub/app.html'}
  const document={scripts:[],readyState:'loading',getElementById(){return null}}
  const fn=vm.runInNewContext(bridge,{document,location})
  await assert.rejects(fn('state',{}),/播放器未就绪/)
  document.readyState='complete'
  document.scripts=[{src:'/app.chunk.1234567.js'}]
  for (const op of ['state','toggle','insert','seek','restore','play','next','exit'])
    await assert.rejects(fn(op,{}),/客户端版本未验证/)
  document.scripts=[{src:'/app.chunk.83304b1.js'}]
  await assert.rejects(fn('state',{}),/播放器未就绪/)
  location.href='https://example.org/'
  await assert.rejects(fn('next',{}),/非网易云主页面/)
})

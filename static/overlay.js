Vue.createApp({setup(){
  const s=Vue.ref({queue:[],style:{}}),draft=Vue.ref({})
  Juke.stream(data=>s.value=data,ok=>{if(!ok)s.value={queue:[],style:{}}})
  addEventListener('message',e=>{if(e.origin===location.origin&&e.source===parent&&parent!==window)draft.value=e.data})
  const v=Vue.computed(()=>({...s.value.style,...draft.value}))
  const pan=Vue.computed(()=>Juke.scroll(s.value.queue?.length||0,v.value.rows,3.35))
  return {...Juke,s,v,pan}
}}).mount('#app')

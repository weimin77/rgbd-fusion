const el=id=>document.getElementById(id), video=el('video'), rgb=el('rgb'), depth=el('depth')
const raw=document.createElement('canvas'), ctx=rgb.getContext('2d'), dc=depth.getContext('2d')
let live, frozen, roi, review, dragging=false, busy=false
const msg=s=>el('message').textContent=s
const fields=['rows','cols','square'].map(el)
function board(){
  return Object.fromEntries(fields.map(input=>[input.id,input.valueAsNumber]))
}
let printUrl
function updateBoard(){
  const link=el('printBoard')
  if(printUrl)URL.revokeObjectURL(printUrl)
  link.removeAttribute('href')
  if(!fields.every(input=>input.validity.valid)){
    el('pattern').textContent='请输入 4–100 行、4–100 列和 1–1000 mm 边长'
    return
  }
  const {rows,cols,square}=board()
  el('pattern').textContent='内角点 '+(rows-1)+' 行 × '+(cols-1)+' 列'
  const w=Math.max(297,cols*square+24), h=Math.max(210,rows*square+24)
  const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${w}mm" height="${h}mm" viewBox="0 0 ${w} ${h}">
    <defs><pattern id="cells" width="${2*square}" height="${2*square}" patternUnits="userSpaceOnUse">
      <rect width="${square}" height="${square}"/><rect x="${square}" y="${square}" width="${square}" height="${square}"/>
    </pattern></defs><rect width="100%" height="100%" fill="white"/>
    <g transform="translate(${(w-cols*square)/2} ${(h-rows*square)/2})">
      <rect width="${cols*square}" height="${rows*square}" fill="url(#cells)"/>
    </g></svg>`
  printUrl=URL.createObjectURL(new Blob([svg],{type:'image/svg+xml'}))
  link.href=printUrl
}
let edited=false
fields.forEach(input=>input.oninput=()=>{edited=true;updateBoard()})
updateBoard()
request('board').then(saved=>{
  if(edited||!saved.rows)return
  fields.forEach(input=>input.value=saved[input.id])
  updateBoard()
}).catch(e=>msg(e.message))

function drawCorners({corners,cols}){
  const stride=cols-1
  const radius=Math.max(3,rgb.width/250)
  ctx.save()
  ctx.beginPath()
  corners.forEach(([x,y],i)=>{
    for(const j of [i%stride?i-1:-1,i-stride]){
      if(j>=0){ctx.moveTo(x,y);ctx.lineTo(...corners[j])}
    }
  })
  ctx.strokeStyle='#10212a';ctx.lineWidth=radius*.85;ctx.stroke()
  ctx.strokeStyle='#40e7bc';ctx.lineWidth=radius*.42;ctx.stroke()
  corners.forEach(([x,y],i)=>{
    ctx.beginPath();ctx.arc(x,y,i?radius:radius*1.6,0,2*Math.PI)
    ctx.fillStyle=i?'#40e7bc':'#ffd54a';ctx.fill()
    ctx.strokeStyle='#10212a';ctx.lineWidth=radius*.34;ctx.stroke()
  })
  ctx.restore()
}
function setReview(result){
  review=result
  el('review').hidden=!review
  el('sample').disabled=!!review
  if(review){
    const {corners,points,plane}=review
    el('stats').textContent=corners.length+' 个角点 · 板面 '+points+'/'+(points+plane.outliers.length)+' 点 · 拟合 RMS '+plane.rms.toFixed(2)+' mm'
  }
  drawDepth()
}

async function request(path,body,headers){
  const response=await fetch('/'+path,body===undefined?{headers}:{method:'POST',body})
  const data=await response.json()
  if(!response.ok) throw Error(data.error||response.status)
  return data
}
function bind(id,fn){
  el(id).onclick=async()=>{
    if(busy)return
    busy=true
    try{await fn()}catch(e){msg(e.message)}finally{busy=false}
  }
}
async function devices(){
  const prev=el('cams').value
  const list=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='videoinput')
  el('cams').replaceChildren(...list.map((d,i)=>new Option(d.label||'相机 '+(i+1),d.deviceId)))
  if(list.some(d=>d.deviceId===prev))el('cams').value=prev
}
let session=null, pollTimer
function resetCapture(){
  session=null
  clearTimeout(pollTimer)
  video.srcObject?.getTracks().forEach(t=>t.stop())
  video.srcObject=null
  live=null
  resume()
  ctx.clearRect(0,0,rgb.width,rgb.height)
  raw.getContext('2d').clearRect(0,0,raw.width,raw.height)
  samplerCtx.clearRect(0,0,sampler.width,sampler.height)
  el('rgbInfo').textContent=''
  el('state').textContent='已关闭'
  el('cams').disabled=false
  el('connect').textContent='开启'
}
async function closeCapture(){
  const id=session
  resetCapture()
  el('connect').disabled=true
  el('connect').textContent='关闭中…'
  try{
    await request('stop',id)
    msg('RGB 和 dToF 已关闭')
  }catch(e){
    navigator.sendBeacon('/stop',id)
    msg('RGB 已关闭，无法确认 dToF 状态。'+e.message)
  }finally{
    el('connect').disabled=false
    el('connect').textContent='开启'
  }
}
window.addEventListener('pagehide',()=>{
  if(session)navigator.sendBeacon('/stop',session)
  resetCapture()
})
bind('connect',async()=>{
  if(session)return closeCapture()
  const id=el('cams').value
  const current=session=crypto.randomUUID()
  el('cams').disabled=el('connect').disabled=true
  el('connect').textContent='开启中…'
  el('state').textContent='正在开启 RGB'
  try{
    const stream=await navigator.mediaDevices.getUserMedia({video:{width:{ideal:1280},height:{ideal:720},deviceId:id?{exact:id}:undefined}})
    if(session!==current){stream.getTracks().forEach(t=>t.stop());return}
    video.srcObject=stream
    const track=stream.getVideoTracks()[0]
    track.onended=()=>{if(session===current)closeCapture()}
    await video.play()
    rgb.width=raw.width=video.videoWidth
    rgb.height=raw.height=video.videoHeight
    await devices()
    if(session!==current)return
    el('cams').value=track.getSettings().deviceId
    el('rgbInfo').textContent=rgb.width+' × '+rgb.height+' · 水平镜像'
    el('state').textContent='正在开启 dToF'
    await request('start',current)
    if(session!==current)return
    el('connect').textContent='关闭'
    msg('已开启 RGB 和 dToF · '+track.label)
    poll(current)
  }catch(e){
    if(session===current){
      navigator.sendBeacon('/stop',current)
      resetCapture()
      msg('开启失败，'+e.message)
    }
  }finally{
    el('connect').disabled=false
  }
})
// Same fixed depth stops as the saved PNGs. Only display pixels are smoothed.
const stops=[0,250,500,750,1000,1500,2000,3000]
function color(z){
  if(!z)return '#000'
  let i=0
  while(i<6 && z>stops[i+1])i++
  const fraction=(Math.min(z,3000)-stops[i])/(stops[i+1]-stops[i])
  return 'hsl('+2*Math.round(120*(i+fraction)/7)+' 91% 55.7%)'
}
function depthSurface(frame,aligned){
  const key=aligned?'alignedMap':'sensorMap'
  if(frame[key])return frame[key]
  const map=document.createElement('canvas')
  map.width=aligned?60:48
  map.height=aligned?31:32
  const brush=map.getContext('2d')
  if(aligned){
    const [w,h]=frame.size
    // Compress projected zones into a display texture. Closest return wins.
    const zones=new Uint16Array(map.width*map.height)
    for(const [x,y,z] of frame.uv){
      const i=Math.floor(y*map.height/h)*map.width+Math.floor(x*map.width/w)
      if(!zones[i]||z<zones[i])zones[i]=z
    }
    zones.forEach((z,i)=>{
      if(z){brush.fillStyle=color(z);brush.fillRect(i%map.width,Math.floor(i/map.width),1,1)}
    })
  }else{
    frame.z.forEach((z,i)=>{
      brush.fillStyle=color(z)
      brush.fillRect(i%48,Math.floor(i/48),1,1)
    })
  }
  frame[key]=map
  return map
}
// Only camera input is mirrored. Frozen canvases and projected UVs already
// use this orientation, so their draw calls must keep the identity transform.
function drawCamera(target){
  const {width,height}=target.canvas
  target.save()
  target.setTransform(-1,0,0,1,width,0)
  target.drawImage(video,0,0,width,height)
  target.restore()
}
function render(){
  const frame=frozen||live
  if(frozen||(video.srcObject&&video.readyState>=2)){
    if(frozen)ctx.drawImage(raw,0,0)
    else drawCamera(ctx)
    if(review)drawCorners(review)
    else if(el('show').checked && frame?.size?.join()===[rgb.width,rgb.height].join()){
      ctx.save()
      ctx.globalAlpha=.57
      ctx.imageSmoothingEnabled=true
      ctx.drawImage(depthSurface(frame,true),0,0,rgb.width,rgb.height)
      ctx.restore()
    }
  }
  requestAnimationFrame(render)
}
function drawDepth(){
  const f=frozen||live
  drawMapped(f)
  const {width:w,height:h}=depth
  dc.fillStyle='#000'
  dc.fillRect(0,0,w,h)
  if(!f){el('range').textContent='';return}
  dc.imageSmoothingEnabled=true
  dc.imageSmoothingQuality='high'
  dc.drawImage(depthSurface(f,false),0,0,w,h)
  if(review){
    dc.fillStyle='rgba(5,12,20,.55)'
    dc.fillRect(0,0,720,480)
    for(const [pixels,fill] of [[review.plane.inliers,'#40e7bc'],[review.plane.outliers,'#ff75c5']]){
      dc.fillStyle=fill
      for(const i of pixels)dc.fillRect(i%48*15,Math.floor(i/48)*15,15,15)
    }
  }
  if(roi){
    const [x,y,u,v]=box()
    dc.strokeStyle='white';dc.lineWidth=3;dc.strokeRect(x*15,y*15,(u-x)*15,(v-y)*15)
  }
}
function box(){
  const [x,y,u,v]=roi
  return [Math.min(x,u),Math.min(y,v),Math.max(x,u)+1,Math.max(y,v)+1]
}
function point(e,w=48,h=32){
  const b=e.currentTarget.getBoundingClientRect()
  return [Math.min(w-1,Math.max(0,Math.floor((e.clientX-b.left)*w/b.width))),
          Math.min(h-1,Math.max(0,Math.floor((e.clientY-b.top)*h/b.height)))]
}
depth.onpointerdown=e=>{
  if(!frozen||review||busy)return
  depth.setPointerCapture(e.pointerId)
  dragging=true;roi=[...point(e),...point(e)];drawDepth()
}
depth.onpointermove=e=>{
  const [x,y]=point(e),z=(frozen||live)?.z[y*48+x]
  el('range').textContent=z?z+' mm':'无深度'
  if(dragging&&!busy&&!review){roi.splice(2,2,x,y);drawDepth()}
}
depth.onpointerleave=()=>el('range').textContent=''
depth.onpointerup=depth.onpointercancel=()=>dragging=false
let cloudWindow
el('cloud').onclick=()=>{
  if(cloudWindow && !cloudWindow.closed){cloudWindow.focus();return}
  cloudWindow=window.open('/cloud','_blank','popup,width=1050,height=740,resizable=yes')
  if(!cloudWindow)msg('请允许本机页面打开弹窗，然后再点击“彩色点云”。')
}

// Read the clean video, without the depth overlay or calibration graphics.
const sampler=document.createElement('canvas')
const samplerCtx=sampler.getContext('2d',{willReadFrequently:true})
const mapped=el('mapped'), mapCtx=mapped.getContext('2d')
const grid=mapCtx.createImageData(48,32)
let mappedFrame, hoveredZone
function showZone(){
  const i=hoveredZone
  el('mapValue').textContent=i==null||!grid.data[4*i+3]?'':(
    'RGB ('+grid.data.slice(4*i,4*i+3).join(', ')+') · '+mappedFrame.z[i]+' mm')
}
mapped.onpointermove=e=>{
  const [x,y]=point(e)
  hoveredZone=y*48+x
  showZone()
}
mapped.onpointerleave=()=>{hoveredZone=null;showZone()}

function drawMapped(f){
  if(f&&mappedFrame===f)return
  mappedFrame=null
  grid.data.fill(0)
  mapCtx.clearRect(0,0,48,32)
  el('mapValue').textContent=''
  const info=el('mapInfo')
  if(!f){info.textContent=session?'等待 dToF 数据':'等待开启采集';return}
  if(!f.size){info.textContent='请先完成联合标定';return}
  const [w,h]=f.size
  if(w!==rgb.width||h!==rgb.height){info.textContent='需要 '+w+' × '+h+' 的标定分辨率';return}
  if(!frozen&&video.readyState<2){info.textContent='等待 RGB 画面';return}
  if(!f.zones?.length){info.textContent='当前帧没有可映射的深度点';return}
  if(sampler.width!==w||sampler.height!==h){sampler.width=w;sampler.height=h}
  if(frozen)samplerCtx.drawImage(raw,0,0)
  else drawCamera(samplerCtx)
  const data=samplerCtx.getImageData(0,0,w,h).data
  // Bilinear sampling at the unrounded calibrated RGB pixel centre.
  for(const [zone,u,v] of f.zones){
    const x=Math.floor(u),y=Math.floor(v),dx=u-x,dy=v-y
    const a=4*(y*w+x),b=a+(x+1<w?4:0),row=y+1<h?4*w:0
    for(let k=0;k<3;k++){
      const top=data[a+k]*(1-dx)+data[b+k]*dx
      const bottom=data[a+row+k]*(1-dx)+data[b+row+k]*dx
      grid.data[4*zone+k]=top*(1-dy)+bottom*dy
    }
    grid.data[4*zone+3]=255
  }
  mapCtx.putImageData(grid,0,0)
  mappedFrame=f
  info.textContent=(frozen?'已冻结':'实时')+' · 已映射 '+f.zones.length+' / 1536 个分区'
  showZone()
  // Share the same clean RGB readback with the live point cloud.
  if(f.xyz&&!f.colors)f.colors=f.uv.map(([x,y])=>{
    const i=4*(y*w+x)
    return [data[i],data[i+1],data[i+2]]
  })
}
window.cloudSnapshot=previous=>{
  if(!session)return {error:'请在工作台点击“开启”'}
  const f=frozen||live
  if(!f)return {error:'等待 dToF 数据'}
  if(!f.size)return {error:'请先在工作台计算标定'}
  if(!frozen && video.readyState<2)return {error:'等待 RGB 画面'}
  const [w,h]=f.size
  if(w!==rgb.width||h!==rgb.height)return {error:'请选择 '+w+' × '+h+' 的标定分辨率'}
  if(!f.xyz)return {error:'正在加载三维坐标'}
  if(!f.xyz.length)return {error:'当前帧没有落入 RGB 视野的深度点'}
  if(previous===f)return null
  const colors=f.colors
  if(!colors)return {error:'等待 RGB 取色'}
  return {source:f, xyz:f.xyz, colors, frame:f.frame, frozen:!!frozen}
}
async function poll(current=null){
  try{
    const f=await request(cloudWindow && !cloudWindow.closed && !frozen?'live?xyz=1':'live',undefined,current?{'X-Capture-Session':current}:{})
    if(session!==current)return
    if(f.expired){
      resetCapture()
      msg('采集连接已过期，请重新开启')
      return
    }
    live=current&&!f.error?f:null
    if(current)el('state').textContent=f.error||'● I²C 在线　帧 '+f.frame+'　有效点 '+f.valid
    el('count').textContent=f.count+' 组'
    const m=f.model
    el('quality').textContent=m?(current&&m.size.join()!==[rgb.width,rgb.height].join()?'分辨率不匹配，叠加已关闭':
      '重投影 '+m.rms.toFixed(2)+' px · 平面 RMS '+m.plane.toFixed(1)+' mm'):'尚未标定'
  }catch(e){if(session!==current)return;live=null;el('state').textContent='预览失败，'+e.message}
  if(!frozen)drawDepth()
  if(current)pollTimer=setTimeout(()=>poll(current),100)
}
function resume(){
  frozen=roi=null;dragging=false;el('freeze').textContent='冻结双帧';setReview(null)
}
bind('freeze',async()=>{
  if(frozen){resume();msg('已恢复实时画面');return}
  if(video.readyState<2||!live)throw Error('请先连接两台设备')
  drawCamera(raw.getContext('2d'))
  frozen=await request('freeze',await new Promise(resolve=>raw.toBlob(resolve,'image/jpeg',.96)))
  if(!session){frozen=null;return}
  drawDepth();el('freeze').textContent='恢复实时';msg('已冻结，深度与 RGB 请求到达时间差 '+frozen.delta+' ms。可框选板面或导出。')
})
for(const id of ['sample','save','undo','solve'])bind(id,async()=>{
  if(['sample','save'].includes(id)&&!frozen)throw Error('请先冻结双帧')
  if(id==='sample'&&!roi)throw Error('请在深度图框选棋盘内部')
  if(id==='sample'&&!fields.every(input=>input.reportValidity()))return
  msg('处理中…')
  const r=await request(id,JSON.stringify({token:frozen?.token,roi:roi&&box(),...board()}))
  if(!session&&['sample','save'].includes(id))return
  if(id==='sample'){
    setReview(r)
    msg('第 '+r.count+' 组已保存。核对角点与板面后点击“恢复实时”，如有误可撤回。')
  }
  if(id==='save')msg('已保存至 '+r.path)
  if(id==='undo'){
    setReview(null)
    msg('剩余 '+r.count+' 组，已有标定参数保留至重新计算')
  }
  if(!session)poll()
  if(id==='solve'){resume();msg('标定完成。请用另一位置的棋盘核对投影。')}
})
devices().catch(e=>msg(e.message));poll();render()

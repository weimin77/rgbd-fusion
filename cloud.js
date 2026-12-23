'use strict'
const get=id=>document.getElementById(id)
const view=get('view'), ctx=view.getContext('2d'), size=get('size')
let snapshot=null, paused=false, drag=null, center=null
let yaw=0, pitch=0, zoom=1, panX=0, panY=0, spanX=1, spanY=1
let width=0, height=0, pending=false

function redraw(){
  if(pending)return
  pending=true
  requestAnimationFrame(draw)
}
function resize(){
  const ratio=window.devicePixelRatio||1
  width=view.clientWidth
  height=view.clientHeight
  view.width=Math.round(width*ratio)
  view.height=Math.round(height*ratio)
  ctx.setTransform(ratio,0,0,ratio,0,0)
  redraw()
}
new ResizeObserver(resize).observe(view)
function setSize(n){
  size.value=n
  get('value').textContent=size.value+' px'
  get('minus').disabled=size.value===size.min
  get('plus').disabled=size.value===size.max
  try{localStorage.setItem('rgbd.pointSize',size.value)}catch{}
  redraw()
}
let initial=6
try{initial=Number(localStorage.getItem('rgbd.pointSize'))||initial}catch{}
setSize(initial)
size.oninput=()=>setSize(size.value)
get('minus').onclick=()=>setSize(+size.value-1)
get('plus').onclick=()=>setSize(+size.value+1)
function fit(all=false){
  yaw=pitch=panX=panY=0
  zoom=1
  center=null
  if(snapshot){
    // Limit outliers' effect on the initial view, without removing any points.
    const trim=all?0:Math.floor(snapshot.count*.01)
    const axes=[0,1,2].map(k=>{
      const values=new Float32Array(snapshot.count)
      for(let i=0;i<values.length;i++)values[i]=snapshot.positions[i*3+k]
      return values.sort()
    })
    const low=axes.map(a=>a[trim]), high=axes.map(a=>a[a.length-1-trim])
    center=low.map((v,i)=>(v+high[i])/2)
    spanX=Math.max(1,high[0]-low[0])
    spanY=Math.max(1,high[1]-low[1])
  }
  redraw()
}
get('fit').onclick=view.ondblclick=()=>fit()
get('all').onclick=()=>fit(true)

let raster,pixels,zBuffer
function draw(){
  pending=false
  ctx.clearRect(0,0,width,height)
  if(!snapshot||!center)return
  const cy=Math.cos(yaw), sy=Math.sin(yaw), cp=Math.cos(pitch), sp=Math.sin(pitch)
  function rotate(x,y,z){
    const d=cy*z-sy*x
    return [cy*x+sy*z,cp*y-sp*d,sp*y+cp*d]
  }
  const scale=.87*Math.min(width/spanX,height/spanY)*zoom, side=+size.value
  // A per-pixel depth buffer avoids sorting hundreds of thousands of points.
  const {positions,rgba,count}=snapshot
  const w=view.width,h=view.height
  if(!w||!h)return
  if(!raster||raster.width!==w||raster.height!==h){
    raster=ctx.createImageData(w,h)
    pixels=new Uint32Array(raster.data.buffer)
    zBuffer=new Float32Array(w*h)
  }
  pixels.fill(0)
  zBuffer.fill(Infinity)
  const ratio=w/width, diameter=Math.max(1,Math.round(side*ratio))
  const offX=(width/2+panX)*ratio-diameter/2,offY=(height/2+panY)*ratio-diameter/2
  for(let i=0;i<count;i++){
    const x=positions[3*i]-center[0],y=positions[3*i+1]-center[1],z=positions[3*i+2]-center[2]
    const d=cy*z-sy*x, distance=sp*y+cp*d
    const left=Math.round(offX+(cy*x+sy*z)*scale*ratio)
    const top=Math.round(offY+(cp*y-sp*d)*scale*ratio)
    const right=Math.min(w,left+diameter),bottom=Math.min(h,top+diameter)
    if(left>=w||right<=0||top>=h||bottom<=0)continue
    for(let row=Math.max(0,top);row<bottom;row++){
      const end=row*w+right
      for(let j=row*w+Math.max(0,left);j<end;j++){
        if(distance<zBuffer[j]){
          zBuffer[j]=distance
          pixels[j]=rgba[i]
        }
      }
    }
  }
  ctx.putImageData(raster,0,0)
  ctx.save()
  ctx.translate(59,height-57)
  ctx.font='bold 12px system-ui'
  ctx.lineWidth=2
  ctx.textAlign='center'
  ctx.textBaseline='middle'
  for(const [axis,name,color] of [[[1,0,0],'X','#ff807c'],[[0,1,0],'Y','#70e4bb'],[[0,0,1],'Z','#77afff']]){
    const [x,y]=rotate(...axis)
    ctx.fillStyle=ctx.strokeStyle=color
    ctx.beginPath();ctx.moveTo(0,0);ctx.lineTo(x*29,y*29);ctx.stroke()
    ctx.fillText(name,x*40,y*40)
  }
  ctx.restore()
  get('info').textContent='RGB 相机坐标系 · mm　'+Math.round(100*zoom)+'%'
}
view.oncontextmenu=e=>e.preventDefault()
view.onpointerdown=e=>{
  if(!snapshot)return
  view.setPointerCapture(e.pointerId)
  drag={x:e.clientX,y:e.clientY,pan:e.button!==0||e.shiftKey}
}
view.onpointermove=e=>{
  if(!drag)return
  const dx=e.clientX-drag.x,dy=e.clientY-drag.y
  drag.x=e.clientX
  drag.y=e.clientY
  if(drag.pan){panX+=dx;panY+=dy}
  else{yaw+=dx*.009;pitch-=dy*.009}
  redraw()
}
view.onlostpointercapture=view.onpointercancel=view.onpointerup=()=>drag=null
view.onwheel=e=>{
  e.preventDefault()
  if(!snapshot)return
  const next=Math.max(.05,Math.min(100,zoom*Math.exp(-Math.sign(e.deltaY)*.13)))
  panX+=(e.offsetX-width/2-panX)*(1-next/zoom)
  panY+=(e.offsetY-height/2-panY)*(1-next/zoom)
  zoom=next
  redraw()
}
function updateStatus(){
  get('pause').disabled=!snapshot
  get('pause').textContent=paused?'继续':'暂停'
  get('status').textContent=snapshot?
    (paused?'已暂停':snapshot.frozen?'已冻结':'实时')+' · 实测　帧 '+snapshot.frame+'　'+snapshot.count+' 点':'等待数据'
}
function refresh(){
  if(paused)return
  let data
  try{data=window.opener?.cloudSnapshot?.(snapshot?.source) ?? null}catch{}
  if(data===null && window.opener && !window.opener.closed && snapshot)return
  if(!data || data.error){
    get('empty').hidden=false
    get('empty').textContent=data?.error||'请从 RGB-D 工作台打开彩色点云'
    snapshot=null
  }else{
    get('empty').hidden=true
    snapshot=data
    snapshot.count=data.xyz.length
    snapshot.positions=new Float32Array(data.xyz.flat())
    snapshot.rgba=Uint32Array.from(data.colors,([r,g,b])=>r|(g<<8)|(b<<16)|0xff000000)
    if(!center)fit()
  }
  updateStatus()
  redraw()
}
get('pause').onclick=()=>{
  paused=!paused
  updateStatus()
  refresh()
}
resize()
refresh()
setInterval(refresh,100)

const dialog = document.querySelector('#viewer-dialog');
const html = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let active = null;

function closeViewer() {
  if(active){active.controller.abort();active.cleanup?.();active=null;}
  if(dialog.open)dialog.close();
}
dialog.addEventListener('close',()=>{if(!dialog.open&&active){active.controller.abort();active.cleanup?.();active=null;}});
dialog.addEventListener('click',event=>{if(event.target===dialog)closeViewer();});

export async function openViewer(file) {
  if(active)closeViewer();
  const session={controller:new AbortController(),cleanup:null};active=session;
  dialog.innerHTML=`<div class="viewer-header"><div class="viewer-file">${file.icon}<div><h2 id="viewer-title">${html(file.name)}</h2><p>${file.ext==='pdf'?'Просмотр чертежа':'Просмотр 3D-модели'}</p></div></div><div class="viewer-header-actions"><a class="btn" href="${html(file.downloadUrl||'/api/download/'+file.id)}" download>↓ Скачать</a><button type="button" class="viewer-close" aria-label="Закрыть просмотр">×</button></div></div><div class="viewer-tools"></div><div class="viewer-stage" aria-label="Область просмотра"><div class="viewer-loading"><span class="spinner"></span>Загрузка файла…</div></div><div class="viewer-status" role="status">Подготовка просмотра</div>`;
  dialog.querySelector('.viewer-close').onclick=closeViewer;
  dialog.showModal();
  const stage=dialog.querySelector('.viewer-stage'),toolbar=dialog.querySelector('.viewer-tools'),status=dialog.querySelector('.viewer-status');
  const context={stage,toolbar,status,session,url:file.url||'/api/preview/'+file.id,isActive:()=>active===session&&!session.controller.signal.aborted};
  try{
    if(file.ext==='pdf')await showPDF(context);
    else if(file.ext==='stl')await showSTL(context);
  }catch(error){
    if(!context.isActive())return;
    stage.innerHTML='<div class="viewer-error"><b>Не удалось открыть файл</b><p></p><span>Файл по-прежнему можно скачать.</span></div>';
    stage.querySelector('p').textContent=error.message||'Ошибка загрузки.';
    status.textContent='Ошибка просмотра';
  }
}

async function showPDF({stage,toolbar,status,session,url,isActive}) {
  const pdfjs=await import('./vendor/pdfjs/pdf.min.mjs');
  if(!isActive())return;
  pdfjs.GlobalWorkerOptions.workerSrc='./vendor/pdfjs/pdf.worker.min.mjs';
  const response=await fetch(url,{signal:session.controller.signal});
  if(!response.ok)throw new Error("Не удалось загрузить PDF");
  const task=pdfjs.getDocument({data:new Uint8Array(await response.arrayBuffer()),cMapUrl:'./vendor/pdfjs/cmaps/',cMapPacked:true,
    standardFontDataUrl:'./vendor/pdfjs/standard_fonts/',wasmUrl:'./vendor/pdfjs/wasm/',iccUrl:'./vendor/pdfjs/iccs/',
    isEvalSupported:false});
  let doc,renderTask,sequence=0,observer;
  session.cleanup=()=>{sequence++;renderTask?.cancel();observer?.disconnect();task.destroy().catch(()=>{});};
  doc=await task.promise;
  if(!isActive())return;
  toolbar.innerHTML='<div class="viewer-toolgroup"><button class="btn small" data-pdf="prev" title="Предыдущая страница">‹</button><label class="viewer-page-label"><input id="pdf-page" type="number" min="1" value="1" aria-label="Номер страницы"><span id="pdf-total"></span></label><button class="btn small" data-pdf="next" title="Следующая страница">›</button></div><div class="viewer-toolgroup"><button class="btn small" data-pdf="minus" title="Уменьшить">−</button><span id="pdf-zoom" class="viewer-value">100%</span><button class="btn small" data-pdf="plus" title="Увеличить">+</button></div><div class="viewer-toolgroup"><button class="btn small" data-pdf="fit">По странице</button><button class="btn small" data-pdf="width">По ширине</button><button class="btn small" data-pdf="rotate" title="Повернуть страницу">↻ Повернуть</button></div>';
  stage.innerHTML='<div class="pdf-paper"><canvas id="pdf-canvas" aria-label="Страница PDF"></canvas></div>';
  stage.classList.add('pdf-stage');
  const canvas=stage.querySelector('canvas'),pageInput=toolbar.querySelector('#pdf-page'),total=toolbar.querySelector('#pdf-total'),zoomLabel=toolbar.querySelector('#pdf-zoom');
  const prev=toolbar.querySelector('[data-pdf="prev"]'),next=toolbar.querySelector('[data-pdf="next"]');
  let pageNumber=1,scale=1,mode='fit',rotation=0;
  pageInput.max=doc.numPages;total.textContent=`/ ${doc.numPages}`;

  async function render(){
    const token=++sequence;
    if(renderTask){renderTask.cancel();try{await renderTask.promise;}catch{}renderTask=null;}
    if(token!==sequence||!isActive())return;
    const page=await doc.getPage(pageNumber);if(token!==sequence||!isActive())return;
    const angle=(page.rotate+rotation)%360;
    const original=page.getViewport({scale:1,rotation:angle});
    if(mode==='fit'||mode==='width'){
      const byWidth=Math.max(.1,(stage.clientWidth-48)/original.width);
      scale=mode==='width'?byWidth:Math.min(byWidth,Math.max(.1,(stage.clientHeight-48)/original.height));
    }
    const viewport=page.getViewport({scale,rotation:angle});
    const pixelRatio=Math.min(window.devicePixelRatio||1,Math.sqrt(24000000/(viewport.width*viewport.height)),10000/Math.max(viewport.width,viewport.height));
    canvas.width=Math.max(1,Math.floor(viewport.width*pixelRatio));canvas.height=Math.max(1,Math.floor(viewport.height*pixelRatio));
    canvas.style.width=viewport.width+'px';canvas.style.height=viewport.height+'px';
    pageInput.value=pageNumber;zoomLabel.textContent=Math.round(scale*100)+'%';prev.disabled=pageNumber<=1;next.disabled=pageNumber>=doc.numPages;
    status.textContent=`Страница ${pageNumber} из ${doc.numPages} · ${Math.round(scale*100)}%`;
    renderTask=page.render({canvas,canvasContext:canvas.getContext('2d'),viewport,transform:[pixelRatio,0,0,pixelRatio,0,0]});
    try{await renderTask.promise;}catch(error){if(error.name!=='RenderingCancelledException'&&isActive())status.textContent='Не удалось отобразить страницу: '+error.message;}
    if(token===sequence)renderTask=null;
  }
  const redraw=()=>render().catch(error=>{if(isActive())status.textContent='Ошибка отображения: '+error.message;});
  toolbar.onclick=e=>{const action=e.target.closest('[data-pdf]')?.dataset.pdf;if(!action)return;
    if(action==='prev')pageNumber=Math.max(1,pageNumber-1);
    if(action==='next')pageNumber=Math.min(doc.numPages,pageNumber+1);
    if(action==='minus'||action==='plus'){mode='manual';scale=Math.max(.1,Math.min(8,scale*(action==='plus'?1.25:.8)));}
    if(action==='fit'||action==='width')mode=action;
    if(action==='rotate')rotation=(rotation+90)%360;
    redraw();
  };
  pageInput.onchange=()=>{pageNumber=Math.max(1,Math.min(doc.numPages,Number.parseInt(pageInput.value,10)||1));redraw();};
  pageInput.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pageInput.blur();}};
  observer=new ResizeObserver(()=>{if(mode!=='manual'&&isActive())redraw();});observer.observe(stage);
  await render();
}

function viewCube(stage,THREE,onSelect){
  const root=document.createElement('div');root.className='view-cube-wrap';root.innerHTML='<button class="cube-home" type="button" title="Изометрия" data-face="iso">⌂</button><div class="view-cube"><button type="button" class="cube-face cube-front" data-face="front" title="Спереди">ПЕРЕД</button><button type="button" class="cube-face cube-back" data-face="back" title="Сзади">ЗАД</button><button type="button" class="cube-face cube-right" data-face="right" title="Справа">ПРАВО</button><button type="button" class="cube-face cube-left" data-face="left" title="Слева">ЛЕВО</button><button type="button" class="cube-face cube-top" data-face="top" title="Сверху">ВЕРХ</button><button type="button" class="cube-face cube-bottom" data-face="bottom" title="Снизу">НИЗ</button></div>';
  stage.append(root);root.onclick=e=>{const face=e.target.closest('[data-face]');if(face)onSelect(face.dataset.face);};
  const cube=root.querySelector('.view-cube');
  return camera=>{const inverse=camera.quaternion.clone().invert();const axes=[new THREE.Vector3(1,0,0),new THREE.Vector3(0,0,-1),new THREE.Vector3(0,-1,0)].map(v=>v.applyQuaternion(inverse));cube.style.transform=`matrix3d(${axes.flatMap(v=>[v.x,-v.y,v.z,0]).concat([0,0,0,1]).join(',')})`;};
}
function viewDirection(THREE,action){return new THREE.Vector3(...({front:[0,-1,0],back:[0,1,0],left:[-1,0,0],right:[1,0,0],top:[0,-.0001,1],bottom:[0,-.0001,-1]}[action]||[1,-1,.85]));}

async function showSTL({stage,toolbar,status,session,url,isActive}) {
  const [THREE,{OrbitControls},{STLLoader}]=await Promise.all([
    import('three'),import('./vendor/three/OrbitControls.js'),import('./vendor/three/STLLoader.js')]);
  if(!isActive())return;
  const response=await fetch(url,{signal:session.controller.signal});
  if(!response.ok)throw new Error('Файл недоступен.');
  const bytes=await response.arrayBuffer();if(!isActive())return;
  const geometry=new STLLoader().parse(bytes);
  const positions=geometry.getAttribute('position');
  if(!positions||positions.count<3){geometry.dispose();throw new Error('STL не содержит геометрии.');}
  geometry.computeBoundingBox();const box=geometry.boundingBox,size=box.getSize(new THREE.Vector3()),center=box.getCenter(new THREE.Vector3());
  const maxSize=Math.max(size.x,size.y,size.z);
  if(!Number.isFinite(maxSize)||maxSize<=0){geometry.dispose();throw new Error('Некорректные размеры STL-модели.');}
  geometry.translate(-center.x,-center.y,-center.z);geometry.scale(1/maxSize,1/maxSize,1/maxSize);
  geometry.computeVertexNormals();geometry.computeBoundingSphere();
  toolbar.innerHTML='<div class="viewer-toolgroup"><button class="btn small" data-stl="reset">Сбросить вид</button><button class="btn small" data-stl="minus" title="Уменьшить">−</button><button class="btn small" data-stl="plus" title="Увеличить">+</button><button class="btn small" data-stl="wire">Каркас</button></div><label class="stl-units">Единицы STL <select id="stl-units" aria-label="Единицы исходного STL"><option value="1">мм</option><option value="0.001">мкм</option><option value="10">см</option><option value="1000">м</option><option value="25.4">дюймы</option></select></label><span class="viewer-hint">Вращение мышью · колесо — масштаб · правая кнопка — перемещение · видовой куб — направление</span>';
  stage.innerHTML='';stage.classList.add('stl-stage');
  const units=toolbar.querySelector('#stl-units');
  const information=()=>`${Math.round(positions.count/3).toLocaleString('ru-RU')} треуг. · ${[size.x,size.y,size.z].map((v,i)=>'XYZ'[i]+': '+Number((v*Number(units.value)).toPrecision(6)).toLocaleString('ru-RU')+' мм').join(' · ')}`;
  const updateInfo=()=>status.textContent=information()+' · Единицы STL: '+units.options[units.selectedIndex].textContent;
  units.onchange=updateInfo;updateInfo();
  const scene=new THREE.Scene();scene.background=new THREE.Color(0xe9eff5);
  const camera=new THREE.PerspectiveCamera(42,1,.01,100);camera.up.set(0,0,1);
  let renderer;
  try{renderer=new THREE.WebGLRenderer({antialias:true,alpha:false});}catch{
    return softwareSTL({THREE,geometry,positions,stage,toolbar,status,session,information});
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,2));
  renderer.outputColorSpace=THREE.SRGBColorSpace;
  stage.append(renderer.domElement);renderer.domElement.setAttribute('aria-label','Интерактивная STL-модель');
  const material=new THREE.MeshStandardMaterial({color:0x7197bd,roughness:.72,metalness:.1,side:THREE.DoubleSide,flatShading:true});
  const mesh=new THREE.Mesh(geometry,material);scene.add(mesh);
  scene.add(new THREE.HemisphereLight(0xffffff,0x7d8fa2,2.1));
  const light=new THREE.DirectionalLight(0xffffff,2.5);light.position.set(3,-4,6);scene.add(light);
  const fill=new THREE.DirectionalLight(0xb9d3e8,1.2);fill.position.set(-4,3,1);scene.add(fill);
  const grid=new THREE.GridHelper(3,24,0xa0b2c4,0xc0cdd9);grid.rotation.x=Math.PI/2;grid.position.z=-geometry.boundingSphere.radius-.03;scene.add(grid);
  const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=false;controls.minDistance=.12;controls.maxDistance=30;controls.zoomSpeed=1;controls.rotateSpeed=.75;controls.panSpeed=.8;
  const syncCube=viewCube(stage,THREE,action=>setView(action));
  const draw=()=>{renderer.render(scene,camera);syncCube(camera);};
  controls.addEventListener('change',draw);
  function resize(){const w=Math.max(1,stage.clientWidth),h=Math.max(1,stage.clientHeight);renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();draw();}
  function setView(action){controls.target.set(0,0,0);const distance=geometry.boundingSphere.radius/Math.sin(THREE.MathUtils.degToRad(camera.fov/2))*1.18*Math.max(1,1/camera.aspect);
    const direction=viewDirection(THREE,action);
    camera.position.copy(direction.normalize().multiplyScalar(distance));controls.update();draw();}
  const observer=new ResizeObserver(resize);observer.observe(stage);resize();setView('iso');
  toolbar.onclick=e=>{const button=e.target.closest('[data-stl]');if(!button)return;const action=button.dataset.stl;
    if(action==='minus'||action==='plus'){const offset=camera.position.clone().sub(controls.target);const factor=action==='plus'?.8:1.25;const distance=THREE.MathUtils.clamp(offset.length()*factor,controls.minDistance,controls.maxDistance);camera.position.copy(controls.target).add(offset.normalize().multiplyScalar(distance));controls.update();draw();}
    else if(action==='wire'){material.wireframe=!material.wireframe;button.classList.toggle('active',material.wireframe);button.setAttribute('aria-pressed',String(material.wireframe));draw();}
    else setView(action);
  };
  session.cleanup=()=>{observer.disconnect();controls.dispose();geometry.dispose();material.dispose();grid.geometry.dispose();grid.material.dispose();renderer.dispose();renderer.forceContextLoss();};
}

// Software rendering keeps the model interactive in browsers without WebGL.
function softwareSTL({THREE,geometry,positions,stage,toolbar,status,session,information}){
  const canvas=document.createElement('canvas');canvas.setAttribute('aria-label','Интерактивная STL-модель');stage.append(canvas);
  const ctx=canvas.getContext('2d');if(!ctx){geometry.dispose();throw new Error('В браузере недоступен 3D-просмотр.');}
  const camera=new THREE.PerspectiveCamera(42,1,.01,100);camera.up.set(0,0,1);
  let azimuth=-.8,elevation=.55,distance=2.8,panX=0,panY=0,wire=false;
  const total=Math.floor(positions.count/3),stride=Math.max(1,Math.ceil(total/50000)),corners=[new THREE.Vector3(),new THREE.Vector3(),new THREE.Vector3()],normal=new THREE.Vector3(),a=new THREE.Vector3(),b=new THREE.Vector3();
  const light=new THREE.Vector3(1,-1,1.8).normalize();let frame=0,drag=null;
  function setView(action){const direction=viewDirection(THREE,action).normalize();azimuth=Math.atan2(direction.y,direction.x);elevation=Math.asin(direction.z);distance=2.8;panX=panY=0;schedule();}
  const syncCube=viewCube(stage,THREE,setView);
  const draw=()=>{const w=canvas.width,h=canvas.height;ctx.fillStyle='#e9eff5';ctx.fillRect(0,0,w,h);camera.aspect=w/h;camera.updateProjectionMatrix();camera.position.set(distance*Math.cos(elevation)*Math.cos(azimuth),distance*Math.cos(elevation)*Math.sin(azimuth),distance*Math.sin(elevation));camera.lookAt(0,0,0);camera.updateMatrixWorld();syncCube(camera);
    const polygons=[];for(let i=0;i<total;i+=stride){for(let j=0;j<3;j++)corners[j].fromBufferAttribute(positions,i*3+j);a.subVectors(corners[1],corners[0]);b.subVectors(corners[2],corners[0]);normal.crossVectors(a,b).normalize();const shade=.35+.55*Math.abs(normal.dot(light));const pts=corners.map(v=>v.project(camera));if(pts.some(v=>!Number.isFinite(v.x)||v.z>1||v.z< -1))continue;polygons.push({z:(pts[0].z+pts[1].z+pts[2].z)/3,coords:pts.flatMap(v=>[(v.x+1)*w/2+panX,(1-v.y)*h/2+panY]),shade});}
    polygons.sort((x,y)=>y.z-x.z);for(const p of polygons){const q=p.coords;ctx.beginPath();ctx.moveTo(q[0],q[1]);ctx.lineTo(q[2],q[3]);ctx.lineTo(q[4],q[5]);ctx.closePath();if(wire){ctx.strokeStyle='#4b7599';ctx.lineWidth=1;ctx.stroke();}else{ctx.fillStyle=`rgb(${Math.round(140*p.shade)},${Math.round(185*p.shade)},${Math.round(226*p.shade)})`;ctx.strokeStyle=ctx.fillStyle;ctx.lineWidth=.5;ctx.fill();ctx.stroke();}}};
  const schedule=()=>{if(!frame)frame=requestAnimationFrame(()=>{frame=0;draw();});};
  const observer=new ResizeObserver(()=>{canvas.width=Math.max(1,stage.clientWidth);canvas.height=Math.max(1,stage.clientHeight);schedule();});observer.observe(stage);
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY,pan:e.button===2};};canvas.onpointerup=canvas.onpointercancel=()=>{drag=null;};canvas.onpointermove=e=>{if(!drag)return;if(drag.pan){panX+=e.clientX-drag.x;panY+=e.clientY-drag.y;}else{azimuth-=(e.clientX-drag.x)*.012;elevation=Math.max(-1.55,Math.min(1.55,elevation+(e.clientY-drag.y)*.012));}drag.x=e.clientX;drag.y=e.clientY;schedule();};canvas.oncontextmenu=e=>e.preventDefault();canvas.onwheel=e=>{e.preventDefault();distance=Math.max(.3,Math.min(25,distance*Math.exp(e.deltaY*.001)));schedule();};
  toolbar.onclick=e=>{const button=e.target.closest('[data-stl]');if(!button)return;const action=button.dataset.stl;if(action==='plus'||action==='minus')distance=Math.max(.3,Math.min(25,distance*(action==='plus'?.8:1.25)));else if(action==='wire'){wire=!wire;button.classList.toggle('active',wire);}else setView(action);schedule();};
  const unitControl=toolbar.querySelector('#stl-units');const updateInfo=()=>status.textContent=information()+(stride>1?' · Упрощённое отображение (программный режим)':' · Программный режим');unitControl.onchange=updateInfo;updateInfo();session.cleanup=()=>{observer.disconnect();cancelAnimationFrame(frame);geometry.dispose();};schedule();
}

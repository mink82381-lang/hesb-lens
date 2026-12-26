// A continuous glass ribbon with a half twist and a rounded rectangular cross section.
const {sin,cos,PI,pow,abs,sqrt,max,min}=Math
function ribbon(){
 const N=168,M=40, points=[],faces=[]
 function point(a,b){
  const bend=1.5*a+.7,r=.68+.055*sin(3*a),soft=x=>Math.sign(x)*pow(abs(x),.52)
  const u=.314*soft(cos(b)),v=.158*soft(sin(b)),R=r+u*cos(bend)+v*sin(bend)
  return [R*cos(a),R*sin(a),.145*sin(3*a-.4)+u*sin(bend)-v*cos(bend)]
 }
 for(let i=0;i<=N;i++)for(let j=0;j<M;j++){
  const a=i*2*PI/N,b=j*2*PI/M,p=point(a,b),q=point(a+.0001,b),r=point(a,b+.0001)
  const normal=p.map((_,d)=>{let e=(d+1)%3,f=(d+2)%3;return (q[e]-p[e])*(r[f]-p[f])-(q[f]-p[f])*(r[e]-p[e])})
  const m=Math.hypot(...normal)
  points.push(...p,...normal.map(k=>k/m))
  const k=i*M+j,l=i*M+(j+1)%M
  if(i<N) faces.push(k,l,k+M,k+M,l,l+M)
 }
 return {points:new Float32Array(points),faces:new Uint16Array(faces)}
}
function glassMaterial(){
 const size=512,pixels=new Uint8Array(size*size*4)
 for(let j=0;j<size;j++)for(let i=0;i<size;i++){
  let x=2*i/size-1,y=2*j/size-1,z=sqrt(max(0,1-x*x-y*y)),rx=2*z*x,ry=2*z*y,rz=2*z*z-1
  let g=(x,w)=>Math.exp(-(x*x)/(w*w)),mix=(a,b,t)=>a.map((v,i)=>v+(b[i]-v)*min(1,max(0,t)))
  let t=.55+.29*sin(ry*3.7+rz*1.5)+.16*rx
  let c=mix([104,65,245],[224,224,255],t)
  c=mix(c,[112,206,255],g(rx-.55*ry-.5,.45)*.85)
  c=mix(c,[78,42,208],g(ry+.3*rx+.34,.085)*.65+g(z-.42,.08)*.6)
  c=mix(c,[245,230,255],g(z-.27,.045))
  c=mix(c,[246,251,255],g(rx+.37*ry+.36,.21)*.8+g(ry-.61,.2)*.92+g(rx-.81,.12))
  c=mix(c,[87,64,221],g(z-.105,.06)*.83)
  c=mix(c,[255,255,255],g(ry+.3*rx+.2,.035)+g(rx+.37*ry+.68,.027)+g(ry-.73,.04)+g(z-.19,.025)+g(z,.045))
  pixels.set([...c,255],(j*size+i)*4)
 }
 return {size,pixels}
}
function mountGlass(canvas){
 const gl=canvas.getContext('webgl',{alpha:true,antialias:true,preserveDrawingBuffer:true})
 if(!gl)return
 const program=gl.createProgram()
 function shader(type,src){const sh=gl.createShader(type);gl.shaderSource(sh,src);gl.compileShader(sh);gl.attachShader(program,sh)}
 shader(gl.VERTEX_SHADER,`attribute vec3 p,n; uniform vec3 rotation; varying vec3 norm; varying vec3 pos;
 vec3 spin(vec3 v){vec3 s=sin(rotation),c=cos(rotation);
 v.yz=mat2(c.x,s.x,-s.x,c.x)*v.yz;
 v.xz=mat2(c.y,s.y,-s.y,c.y)*v.xz;
 v.xy=mat2(c.z,s.z,-s.z,c.z)*v.xy;
 return v;}
 void main(){pos=spin(p);norm=spin(n);gl_Position=vec4(pos.xy*.96,-pos.z*.7,1.0);}`)
 shader(gl.FRAGMENT_SHADER,`precision mediump float; varying vec3 norm,pos; uniform sampler2D tex; uniform vec2 mouse;
 void main(){vec3 a=normalize(norm);if(a.z<0.)a=-a;
 vec3 color=texture2D(tex,a.xy*.5+.5+mouse*.025).rgb;
 color+=vec3(.1,.08,.03)*pos.z;
 gl_FragColor=vec4(color,1.);}`)
 gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS))return
 gl.useProgram(program)
 const {points,faces}=ribbon(),{size,pixels}=glassMaterial()
 gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());gl.bufferData(gl.ARRAY_BUFFER,points,gl.STATIC_DRAW)
 gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,gl.createBuffer());gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,faces,gl.STATIC_DRAW)
 for(let [i,k] of ['p','n'].entries()){let loc=gl.getAttribLocation(program,k);gl.enableVertexAttribArray(loc);gl.vertexAttribPointer(loc,3,gl.FLOAT,false,24,i*12)}
 gl.bindTexture(gl.TEXTURE_2D,gl.createTexture());gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,size,size,0,gl.RGBA,gl.UNSIGNED_BYTE,pixels)
 gl.generateMipmap(gl.TEXTURE_2D);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE)
 gl.enable(gl.DEPTH_TEST)
 const angle=gl.getUniformLocation(program,'rotation'),light=gl.getUniformLocation(program,'mouse')
 return (t,x,y,scroll)=>{
 gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT)
 gl.uniform3f(angle,.31+.16*sin(t*.21)+y*.18,.41+x*.26+.16*sin(t*.19)+scroll*.25,-.2+.24*sin(t*.23)+x*.08)
 gl.uniform2f(light,x,y);gl.drawElements(gl.TRIANGLES,faces.length,gl.UNSIGNED_SHORT,0)
 canvas.style.background='none'
 }
}

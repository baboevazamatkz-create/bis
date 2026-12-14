// Perspective construction drawing. One repeated floor per structural level.
function Block({ x, y, floors, width, depth }: { x:number; y:number; floors:number; width:number; depth:number }) {
  const h = floors * 11;
  const left = Math.round(width * .24), right = Math.round(depth * .35);
  return <g transform={`translate(${x} ${y})`}>
    <path fill="var(--building)" d={`M0 0l${width} ${left} ${depth} ${-right}v${h}l${-depth} ${right} ${-width} ${-left}z`}/>
    <path fill="currentColor" fillOpacity=".16" d={`M${width} ${left}l${depth} ${-right}v${h}l${-depth} ${right}z`}/>
    <path fill="var(--building)" d={`M0 0l${depth} ${-right} ${width} ${left} ${-depth} ${right}Z`}/>
    {Array.from({length: floors},(_,i)=><g key={i} transform={`translate(0 ${i*11})`}>
      <path d={`M-2 0l${width+2} ${left} ${depth+2} ${-right}m0 2l${-depth-2} ${right} ${-width-2} ${-left}`}/>
      {Array.from({length:8},(_,k)=><path key={k} d={`M${(k+0.4)*width/8} ${(k+.4)*left/8+2}v9m2 -9v9`}/>)}
      {Array.from({length:5},(_,k)=><path key={k} d={`M${width+k*depth/5} ${left+2-k*right/5}v9m2 -9v9`}/>)}
    </g>)}
  </g>;
}

export default function SiteDrawing() {
  return <svg className="site-art" aria-hidden="true" viewBox="0 0 460 200" stroke="currentColor" strokeWidth=".85" fill="none">
    <g opacity=".3">
      <path strokeDasharray="5 3" d="M0 163h460M0 93h460M92 5v195M324 15v185M422 44v156"/>
      <path d="M30 194 380 81M67 100l348 90M88 35h345M196 12v170M150 17v184M84 75h332"/>
      {[65,117,176,389,426].map((x,i)=><g key={x} transform={`translate(${x} ${122+i%3*14})`}><path d="M0 72V0h15v-9h12V0h14v72"/><path strokeWidth="3" strokeDasharray="2 3" d="M6 6v72M14 6v72M22 6v72M30 6v72"/></g>)}
    </g>
    <g transform="translate(277 9)" strokeWidth="1.15">
      <path d="M0 185V33h11v152M-148 33V25L6 23l50 1v9ZM-139 25 6 0l42 24M-76 24 6 0l4 23H0L6 0M-111 33v48m4-48v48m-5 0h6l-3 5v5q-4 2-4-2"/>
      <path fill="currentColor" fillOpacity=".32" d="M32 33h23v12H32zM-10 33h11v15h-15z"/>
      {Array.from({length:14},(_,i)=><path key={i} d={`M0 ${33+i*11}l11 11h-11l11-11M${-146+i*14} 33l7-8 7 8`}/>)}
    </g>
    <g opacity=".66"><Block x={336} y={117} width={52} depth={34} floors={9}/></g>
    <Block x={216} y={77} width={69} depth={48} floors={12}/>
    <Block x={304} y={132} width={62} depth={34} floors={8}/>
    <Block x={130} y={139} width={82} depth={43} floors={7}/>
    <path d="M196 198V63m-5 4h10m-10 53h10M215 77V50M333 77V55M129 139v-17M212 159v-19M66 189h383" opacity=".65"/>
  </svg>;
}

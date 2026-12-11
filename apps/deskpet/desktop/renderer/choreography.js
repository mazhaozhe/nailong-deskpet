// Times are fractions of one performance. Each pose uses the original atlas;
// offsets, rotation (degrees) and vertical squash interpolate about the feet.
const PetMotion = (() => {
  const poses = {
    peek: [[0,'r06_c00',0,0,0],[.38,'r06_c01',-5,0,-5],[.74,'r06_c02',2,0,2],[1,'r00_c00',0,0,0]],
    greet: [[0,'r00_c00',0,0,0],[.4,'r03_c01',3,-3,4],[.76,'r03_c02',2,0,2],[1,'r00_c00',0,0,0]],
    makeRoom: [[0,'r05_c00',0,0,0],[.22,'r05_c01',-2,0,-2],[.44,'r05_c02',-5,0,-3],[.62,'r05_c03',-9,0,-2],[.75,'r05_c03',-10,0,1,.98],[1,'r05_c03',-10,0,0]],
    read: [[0,'r00_c00',0,0,0],[.28,'r10_c02',-3,0,-3,.98],[.73,'r10_c00',4,0,4,.97],[1,'r00_c00',0,0,0]],
    chin: [[0,'r08_c00',0,0,0],[.35,'r08_c01',-2,0,-3,.98],[.65,'r08_c03',-2,0,-3,.98],[1,'r08_c00',0,0,0]],
    stack: [[0,'r00_c00',0,0,0],[.28,'r03_c01',-2,0,-3],[.52,'r00_c03',2,0,2,.98],[.72,'r05_c02',0,0,0,.95],[1,'r04_c00',0,0,0]],
    tuck: [[0,'r05_c00',0,0,0],[.32,'r05_c01',0,0,-2],[.65,'r05_c02',0,0,-3],[1,'r05_c03',0,0,0]],
    nap: [[0,'r05_c03',0,0,0],[.2,'r05_c04',0,0,0],[.5,'r05_c05',0,0,0],[1,'r05_c07',0,0,0]],
    wake: [[0,'r05_c07',0,0,0],[.23,'r05_c04',0,0,-2],[.46,'r05_c03',0,0,0],[.7,'r05_c02',0,0,0],[.85,'r05_c01',0,-2,1],[1,'r00_c00',0,0,0]],
    keepsake: [[0,'r00_c00',0,0,0],[.3,'r00_c01',0,0,-2],[.58,'r03_c01',0,-5,2],[.78,'r03_c02',0,-5,2],[1,'r00_c00',0,0,0]],
    listen: [[0,'r06_c02',0,0,0],[.34,'r06_c04',2,0,5],[.74,'r06_c04',2,0,5],[1,'r06_c02',0,0,0]],
    nuzzle: [[0,'r08_c00',0,0,0],[.4,'r08_c01',-5,0,-6],[.63,'r08_c03',-3,0,-3],[.82,'r08_c03',-5,0,-5],[1,'r08_c00',0,0,0]],
    hide: [[0,'r08_c00',0,0,0],[.3,'r08_c02',0,0,1,.94],[.7,'r08_c03',0,0,-2,.95],[1,'r08_c04',0,0,0]],
    nod: [[0,'r00_c00',0,0,0],[.42,'r00_c01',0,0,1,.94],[.7,'r00_c02',0,-1,0],[1,'r00_c00',0,0,0]],
    collect: [[0,'r03_c01',-2,0,-3],[.52,'r00_c00',2,0,3,.97],[1,'r00_c00',0,0,0]],
    dangle: [[0,'r06_c02',0,0,-2],[.5,'r06_c02',1,-2,3],[1,'r06_c02',0,0,-2]],
    descend: [[0,'r05_c01',0,0,0],[.5,'r05_c01',0,0,-2,.94],[1,'r05_c01',0,0,0]],
    settle: [[0,'r05_c01',0,-2,0],[.22,'r05_c02',0,0,0,.92],[.58,'r05_c01',0,0,1],[1,'r00_c00',0,0,0]]
  };

  function draw(ctx, frames, images, name, t) {
    const track = poses[name];
    let i = 0;
    while (i < track.length - 2 && t >= track[i+1][0]) i++;
    const a = track[i], b = track[i+1];
    const u = (t-a[0])/(b[0]-a[0]);
    const s = u*u*(3-2*u);
    const mix = (x,y) => x+(y-x)*s;
    const frame = frames.get(u < .5 ? a[1] : b[1]);
    ctx.save();
    ctx.translate(96+mix(a[2],b[2]),203+mix(a[3],b[3]));
    ctx.rotate(mix(a[4],b[4])*Math.PI/180);
    ctx.scale(1,mix(a[5] ?? 1,b[5] ?? 1));
    ctx.translate(-96,-203);
    ctx.drawImage(images.get(frame.name),frame.ox,frame.oy,frame.w,frame.h);
    if (['read','chin','stack','collect','keepsake'].includes(name)) {
      const card = name === 'keepsake';
      const reach = Math.sin(t*Math.PI);
      const x = card ? 88-13*reach : 91+(name === 'collect' ? 27*t : 0);
      const y = card ? 116-7*reach : 120+(name === 'stack' ? 16*reach : 0);
      ctx.translate(x,y);
      ctx.rotate(card ? -.12*reach : -.13);
      ctx.fillStyle = '#fff1cc';
      ctx.strokeStyle = '#69523c';
      ctx.lineWidth = 2;
      if (name === 'stack') { ctx.fillRect(-19,-10,40,24); ctx.strokeRect(-19,-10,40,24); }
      ctx.fillRect(-21,-14,40,24);
      ctx.strokeRect(-21,-14,40,24);
      if (card) {
        ctx.fillStyle = '#cc735a';
        ctx.font = '15px sans-serif';
        ctx.fillText('♥',-7,5);
      } else {
        ctx.fillStyle = '#a58c67';
        ctx.fillRect(-15,-7,25,2);
        ctx.fillRect(-15,0,17,2);
      }
    }
    ctx.restore();
  }
  return { poses, draw };
})();

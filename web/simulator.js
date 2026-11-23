const $ = selector => document.querySelector(selector);
const ink = {ground:"#177b68", high:"#3d66af", buffer:"#a56b2d", pack:"#7854a6", transfer:"#b3632f",
             break:"#596677", repair:"#ac352b"};
const focus = new Set(["switch", "buffer", "deadline", "shift", "break", "repair"]);
const mapPoint = ([x,y]) => [x * 17.2 + 35, y * 13.8 + 15];
const lerp = (a,b,t) => [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
const distance = (a,b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const formatTime = seconds => {
  const mins = (480 + Math.floor(seconds / 60)) % 1440;
  return String(Math.floor(mins / 60)).padStart(2,"0") + ":" + String(mins % 60).padStart(2,"0");
};

function pathPoint(path, progress) {
  const segments = path.slice(1).map((point,i) => distance(path[i],point));
  let remaining = segments.reduce((a,b) => a + b,0) * progress;
  for (let i = 0; i < segments.length; i++) {
    if (remaining < segments[i]) return lerp(path[i],path[i+1],remaining / segments[i]);
    remaining -= segments[i];
  }
  return path.at(-1);
}

function activeAt(items, time) {
  let low = 0;
  let high = items.length;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (items[mid].t <= time) low = mid + 1;
    else high = mid;
  }
  return low - 1;
}

function pose(worker, time, hubs) {
  const job = worker.job;
  if (!job) return {point:hubs[worker.zone], phase:worker.on_break ? "break" : "idle"};
  if (worker.zone === "pack") return {point:hubs.pack, phase:"pack"};
  if (time < job.move_end) {
    return {point:pathPoint(job.move_path, (time - job.start) / (job.move_end - job.start)),
            phase:"transfer", route:job.move_path};
  }
  const repairs = job.repairs ?? [];
  const repairing = repairs.some(([start,end]) => start <= time && time < end);
  const paused = repairs.reduce((sum,[start,end]) => sum + Math.max(0,Math.min(time,end) - start),0);
  const elapsed = time - job.move_end - paused;
  let point = job.path[0];
  let begin = 0;
  for (const step of job.steps) {
    if (elapsed < step.end) {
      return {point:lerp(point,step.point,Math.max(0,elapsed - begin) / (step.end - begin)),
              phase:repairing ? "repair" : step.phase, tier:step.tier, route:job.path};
    }
    point = step.point;
    begin = step.end;
  }
  return {point, phase:"drop"};
}

export class Simulator {
  constructor(hubs) {
    this.hubs = hubs;
    this.canvas = $("#map");
    this.ctx = this.canvas.getContext("2d");
    this.canvas.width = 1500;
    this.canvas.height = 750;
    this.time = 0;
    this.playing = false;
    this.needsDraw = true;
    this.liveIds = Object.fromEntries(["ground","high","buffer","pack","lifts"].map(z => [z,$("#q-"+z)]));
    $("#play").onclick = () => this.playing ? this.pause() : this.play();
    $("#reset").onclick = () => this.seek(0);
    $("#scrub").oninput = () => this.seek(Number($("#scrub").value));
    $("#shift-select").onchange = () => this.seek(Number($("#shift-select").value) * this.shiftSeconds);
    $("#crew").ontoggle = () => {
      if ($("#crew").open && this.data) this.update();
    };
    $("#step").onclick = () => {
      const index = activeAt(this.keyEvents,this.time) + 1;
      this.seek(this.keyEvents[index]?.t ?? this.data.horizon);
    };
    this.draw(null);
  }

  set(data) {
    this.pause();
    this.data = data;
    this.keyEvents = data.events.filter(e => focus.has(e.type));
    this.drops = data.events.filter(e => e.type === "buffer" && e.units);
    this.keyEvents = this.keyEvents.length ? this.keyEvents : data.events;
    this.shiftSeconds = data.config.shift_minutes * 60;
    this.shiftsPerDay = data.config.shifts_per_day ?? 1;
    this.shiftCount = (data.config.work_days ?? 1) * this.shiftsPerDay;
    this.crewFrame = null;
    const shifts = $("#shift-select");
    shifts.replaceChildren(...Array.from({length:this.shiftCount},(_,index) =>
      new Option(this.shiftLabel(index),index)));
    shifts.hidden = this.shiftCount === 1;
    $("#crew").hidden = data.frames[0].workers[0]?.pace === undefined;
    $("#interruptions").hidden = data.frames[0].breaks_active === undefined;
    $("#scrub").max = data.horizon;
    for (const id of ["play","reset","scrub","step"]) $("#"+id).disabled = false;
    $("#roster").textContent = data.config.ground_workers + data.config.high_workers + data.config.flex_workers +
      " комплект. · " + data.config.lifts + " подъём. · " + data.config.packers + " упак.";
    this.seek(0);
  }

  seek(time) {
    this.pause();
    this.time = time;
    this.update();
  }

  pause() {
    this.playing = false;
    cancelAnimationFrame(this.animation);
    $("#play").textContent = "▶ Пуск";
  }

  play() {
    if (!this.data) return;
    if (this.time >= this.data.horizon) this.time = 0;
    this.playing = true;
    $("#play").textContent = "Ⅱ Пауза";
    let last = performance.now();
    const tick = now => {
      const dt = (now - last) / 1000;
      last = now;
      this.time = Math.min(this.data.horizon, this.time + Math.min(dt,.1) * Number($("#speed").value));
      this.update();
      if (this.time >= this.data.horizon) this.pause();
      if (this.playing) this.animation = requestAnimationFrame(tick);
    };
    this.animation = requestAnimationFrame(tick);
  }

  shiftLabel(index) {
    return "День " + (1 + Math.floor(index / this.shiftsPerDay)) + " · смена " + (1 + index % this.shiftsPerDay);
  }

  showCrew(frame) {
    if (!$("#crew").open || frame === this.crewFrame) return;
    this.crewFrame = frame;
    const percent = new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1,signDisplay:"exceptZero"});
    const entries = frame.workers.map(worker => {
      const entry = document.createElement("span");
      const pace = percent.format(100 * ((worker.pace ?? 1) - 1)) + "%";
      const repair = worker.job?.repairs?.some(([start,end]) => start <= frame.t && frame.t < end);
      const status = worker.on_break ? " · перерыв" : repair ? " · ремонт" : "";
      entry.textContent = worker.id + " · " + pace + status;
      return entry;
    });
    const crew = frame.workers[0]?.crew;
    const summary = $("#crew summary");
    summary.textContent = crew ? "Темп сотрудников · бригада " + crew : "Темп сотрудников";
    $("#crew-paces").replaceChildren(...entries);
  }

  update() {
    const frame = this.data.frames[Math.max(0,activeAt(this.data.frames,this.time))];
    const event = this.keyEvents[activeAt(this.keyEvents,this.time)];
    const isEnd = this.time >= this.data.horizon;
    const index = Math.min(this.shiftCount - 1,Math.floor(this.time / this.shiftSeconds));
    const elapsedToday = this.time - Math.floor(index / this.shiftsPerDay) * this.shiftSeconds * this.shiftsPerDay;
    const clock = formatTime(elapsedToday);
    $("#time").textContent = clock;
    $("#shift-select").value = index;
    $("#scrub").value = Math.floor(this.time);
    $("#scrub").setAttribute("aria-valuetext",this.shiftLabel(index) + " · " + clock);
    for (const [zone,element] of Object.entries(this.liveIds)) {
      element.textContent = zone === "lifts" ? frame.lifts+" / "+this.data.config.lifts : frame[zone];
      element.classList.toggle("warn", frame[zone] >= 10 && zone !== "lifts");
    }
    $("#q-interruptions").textContent = (frame.breaks_active ?? 0) + " / " + (frame.broken_lifts ?? 0);
    this.showCrew(frame);
    $("#k-arrived").textContent = frame.arrived;
    $("#k-shipped").textContent = frame.shipped;
    $("#k-late").textContent = frame.late;
    $("#k-otd").textContent = this.data.metrics.otd === null ? "—" :
      (100 * this.data.metrics.otd).toLocaleString("ru-RU",{maximumFractionDigits:1})+"%";
    $("#step").disabled = isEnd;
    $(".live-event").dataset.type = isEnd ? "" : event?.type ?? "";
    $("#event-title").textContent = isEnd ? "Период завершён" : event?.title ?? "Начало смены";
    $("#event-detail").textContent = isEnd ? this.data.metrics.unfinished+" заказов остались незавершёнными." :
      event?.detail ?? "Здесь появятся переводы, сдача товара и просрочки.";
    this.draw(frame);
  }

  draw(frame) {
    const ctx = this.ctx;
    ctx.setTransform(1.5,0,0,1.5,0,0);
    const box = (x,y,w,h,r,fill,stroke) => {
      ctx.beginPath(); ctx.roundRect(x,y,w,h,r); ctx.fillStyle = fill; ctx.fill();
      if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 1; ctx.stroke(); }
    };
    const label = (value,x,y,size,color="#253937",weight=600,center=false) => {
      ctx.font = weight+" "+size+"px Segoe UI, sans-serif";
      ctx.textAlign = center ? "center" : "left"; ctx.textBaseline = "middle";
      ctx.fillStyle = color; ctx.fillText(value,x,y);
    };
    const line = (points,color,width,dash=[]) => {
      ctx.beginPath(); ctx.setLineDash(dash); ctx.lineWidth = width; ctx.lineCap = "round"; ctx.lineJoin = "round";
      points.forEach(([x,y],i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
      ctx.strokeStyle = color; ctx.stroke(); ctx.setLineDash([]);
    };
    const flow = (points,color) => {
      line(points,color,2.4);
      const [a,b] = points.slice(-2);
      const angle = Math.atan2(b[1]-a[1],b[0]-a[0]);
      line([[b[0]-9*Math.cos(angle-.45),b[1]-9*Math.sin(angle-.45)],b,
            [b[0]-9*Math.cos(angle+.45),b[1]-9*Math.sin(angle+.45)]],color,2.4);
    };
    box(0,0,1000,500,0,"#edf2f0");
    for (const z of ["ground","high"]) {
      const high = z === "high";
      const start = high ? 511 : 18;
      const tint = high ? "#edf2fb" : "#e7f2ee";
      const rail = high ? "#c7d8f0" : "#c3ded4";
      box(start,16,471,294,13,tint,rail);
      label(high?"Высотный отбор":"Наземный отбор",start+18,37,23);
      box(start+354,25,99,26,7,"#fff",rail);
      label(high?"Ярусы 2–3":"Ярус 1",start+403,38,15,ink[z],700,true);
      for (let aisle = 1; aisle <= 3; aisle++) {
        const sx = mapPoint([(high?33:7)+6*(aisle-1),0])[0];
        line([[sx,66],[sx,280]],rail,1.4,[3,7]);
        for (let bay = 1; bay <= 5; bay++) {
          const sy = mapPoint([0,5+3*(bay-1)])[1];
          for (const offset of [-35,9]) {
            box(sx+offset,sy-10,25,20,4,high?"#a9c3e6":"#a9d0c3",rail);
            line([[sx+offset+5,sy+2],[sx+offset+19,sy+2]],high?"#86a7d3":"#7db4a3",1.2);
            if (high) line([[sx+offset+5,sy-3],[sx+offset+19,sy-3]],"#86a7d3",1.2);
          }
        }
        label("П"+aisle,sx,268,11,"#536d6a",600,true);
      }
    }
    line([[88,291],[915,291]],"#c9d7d3",1,[5,6]);
    box(319,316,360,53,11,"#fff4e1","#e7cea7");
    box(319,396,360,62,11,"#f4edfa","#ddd0ee");
    box(753,396,218,62,11,"#e4f1eb","#cadfd5");
    flow([[384,306],[384,326]],ink.ground);
    flow([[620,306],[620,326]],ink.high);
    flow([[499,370],[499,388]],"#a98855");
    flow([[684,426],[745,426]],"#6a8580");
    label("Накопитель",499,337,22,"#563b23",700,true);
    label((frame?.buffer ?? 0)+" неполных волн",499,357,13,"#7d5938",600,true);
    label("Упаковка",499,415,21,"#514069",700,true);
    label("В отгрузку",862,426,22,"#295447",700,true);
    if (!frame) return;

    const shown = frame.workers.map(worker => ({worker, ...pose(worker,this.time,this.hubs)}));
    for (const mark of shown) {
      if (mark.route) line(mark.route.map(mapPoint),ink[mark.phase === "transfer" ? "transfer" : mark.worker.zone]+"52",
                           mark.phase === "transfer" ? 3 : 2,mark.phase === "transfer" ? [7,6] : [4,6]);
    }
    const drop = this.drops[activeAt(this.drops,this.time)];
    if (drop && this.time-drop.t < 85) {
      const [x] = mapPoint(this.hubs[drop.zone]);
      const tint = ink.buffer;
      box(x-27,345,54,21,5,tint,null);
      label("+"+drop.units,x,356,13,"#fff",720,true);
    }
    const occupied = [];
    for (const mark of shown) {
      const {worker,phase,tier,point} = mark;
      let [x,y] = mapPoint(point);
      if (worker.zone === "pack") {
        x = 345 + (Number(worker.id.slice(1))-1) * Math.min(56,270 / Math.max(1,this.data.config.packers-1));
        y = 443;
      }
      const overlap = occupied.filter(([a,b]) => Math.abs(a-x)<25 && Math.abs(b-y)<16).length;
      occupied.push([x,y]);
      y += Math.floor((overlap+1)/2) * (overlap % 2 ? 16 : -16);
      const tint = ink[phase] ?? ink[worker.zone];
      const idle = phase === "idle";
      const lift = worker.job?.equipment && phase !== "transfer";
      box(x-16,y-10,32,20,6,idle?"#ffffff":tint,tint);
      label(worker.id,x,y+1,12,idle?tint:"#fff",750,true);
      if (lift) {
        box(x + 17,y-8,23,16,5,phase === "repair" ? ink.repair : "#233c65");
        label(worker.job.equipment,x+28,y+1,10,"#fff",700,true);
      }
      if (phase === "take" || phase === "lift") {
        box(x-13,y-28,26,15,4,"#fff",tint);
        label("Я"+tier,x,y-20,10,tint,700,true);
      }
    }
  }
}


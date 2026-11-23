import {Simulator} from "./simulator.js";
import {showExperiments, singleResults} from "./experiments.js";

const get = selector => document.querySelector(selector);
const mixColors = ["#258b72","#547ec4","#6a59a0"];
const quickFields = {rate:"arrival_rate",lifts:"lifts",packers:"packers"};
const groups = {
  "flow-settings": [
    ["work_days","Рабочих дней",1,7,1],
    ["shifts_per_day","Смен в день",1,3,1],
    ["shift_minutes","Продолжительность смены, мин",60,1440,1],
    ["arrivals_minutes","Поступление заказов, мин",10,1440,1],
    ["seed","Зерно генератора",0,2147483647,1]
  ],
  "pick-settings": [
    ["wave_orders","Заказов в волне",1,35,1],
    ["wave_wait_minutes","Ожидание выпуска волны, мин",1,90,.1],
    ["cart_units","Товаров в маршруте",1,60,1],
    ["transfer_minutes","Переход между зонами, мин",0,40,.1],
    ["ground_seconds_per_unit","Отбор внизу, с/ед.",2,300,.1],
    ["high_seconds_per_unit","Отбор наверху, с/ед.",2,300,.1],
    ["lift_seconds_per_tier","Подъём на ярус, с",0,300,.1],
    ["ground_speed_m_s","Скорость без подъёмника, м/с",.1,4,.01],
    ["high_speed_m_s","Скорость с подъёмником, м/с",.1,4,.01],
    ["route_setup_seconds","Подготовка маршрута, с",0,300,.1],
    ["handoff_seconds","Сдача в накопитель, с",0,300,.1],
    ["risk_buffer_minutes","Граница срочности, мин",1,60,.1]
  ],
  "pack-settings": [
    ["pack_setup_seconds","Подготовка упаковки, с",0,300,.1],
    ["pack_seconds_per_unit","Упаковка товара, с/ед.",1,180,.1]
  ],
  "stochastic-settings": [
    ["operation_jitter_pct","Разброс операций, ±%",0,80,.1],
    ["lift_jitter_seconds","Разброс подъёма на ярус, ±с",0,120,.1],
    ["mood_pct","Разброс темпа сотрудника, ±%",0,50,.1],
    ["break_minutes","Перерыв, мин",0,120,.1],
    ["break_jitter_minutes","Разброс перерыва, ±мин",0,60,.1],
    ["failure_pct_per_hour","Вероятность поломки за час работы, %",0,99,.1],
    ["repair_minutes","Ремонт, мин",.1,240,.1],
    ["repair_jitter_minutes","Разброс ремонта, ±мин",0,120,.1]
  ]
};
const files = {orders_csv:"orders-file",locations_csv:"locations-file"};
const tierIds = ["tier-1","tier-2","tier-3"];
const mixNames = {balanced:"Смешанный спрос",ground:"90% на ярусе 1",tier2:"90% на ярусе 2",
                  tier3:"90% на ярусе 3",shift:"Смена яруса в течение смены",
                  custom:"Свои доли",legacy:"По доле высотных заказов"};
let setup, simulator, experiments, activeData, controller, timer, request = 0;
const offline = Boolean(window.warehouseTraces);

async function json(url, options) {
  const response = await fetch(url,options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "Ошибка запроса.");
  return value;
}

function options(selector, values) {
  const control = get(selector);
  for (const [key,label] of Object.entries(values)) control.add(new Option(label,key));
}

function addFields() {
  for (const [group, specs] of Object.entries(groups)) {
    for (const [id,title,min,max,step] of specs) {
      const label = document.createElement("label");
      label.textContent = title;
      const input = document.createElement("input");
      Object.assign(input,{id,type:"number",min,max,step,required:true});
      label.append(input);
      get("#"+group).append(label);
    }
  }
  options("#demand-mix",mixNames);
  const legacy = document.createElement("label");
  legacy.id = "legacy-share";
  legacy.innerHTML = 'Заказы с высотными позициями, %<input id="high-share" type="number" min="0" max="100" step=".1" required>';
  get("#flow-settings").append(legacy);
}

function presetConfig() {
  const config = setup.preset_configurations[get("#preset").value][get("#staff").value];
  return {...config,...setup.live_defaults};
}

function updateDemand() {
  const mix = get("#demand-mix").value;
  get("#tier-settings").hidden = mix !== "custom";
  get("#legacy-share").hidden = mix !== "legacy";
  get("#high-share").disabled = mix !== "legacy";
  const total = tierIds.reduce((sum,id) => sum + (get("#"+id).valueAsNumber || 0),0);
  const invalid = Math.abs(total-100) > .00001;
  for (const id of tierIds) get("#"+id).disabled = mix !== "custom";
  get("#tier-total").textContent = "Сумма: " + (Math.round(total*100)/100).toLocaleString("ru-RU") + "%";
  return mix !== "custom" || !invalid;
}

function populate(config) {
  for (const [id,key] of Object.entries(quickFields)) get("#"+id).value = config[key];
  for (const [id] of Object.values(groups).flat()) get("#"+id).value = id === "seed" ? 4327 : config[id];
  get("#pickers").value = config.ground_workers + config.high_workers + config.flex_workers;
  get("#demand-mix").value = config.demand_mix;
  get("#profile").value = config.profile;
  get("#high-share").value = Math.round(config.high_share * 1000) / 10;
  const weights = setup.demand_mixes[config.demand_mix] ?? config.tier_weights;
  tierIds.forEach((id,index) => { get("#"+id).value = Math.round(weights[index]*1000)/10; });
  updateDemand();
}

function message(text, details=text) {
  get("#run-status").textContent = text;
  get("#settings-status").textContent = details;
}

async function payload(strategy, preset, staff, seq) {
  if (offline) return {strategy,preset,staff};
  const config = {fixed_home:setup.presets[preset].config.fixed_home ?? setup.config.fixed_home,
                  profile:get("#profile").value, demand_mix:get("#demand-mix").value};
  for (const [id,key] of Object.entries(quickFields)) config[key] = get("#"+id).valueAsNumber;
  for (const [id] of Object.values(groups).flat()) {
    if (id !== "seed") config[id] = get("#"+id).valueAsNumber;
  }
  if (config.demand_mix === "custom") config.tier_weights = tierIds.map(id => get("#"+id).valueAsNumber / 100);
  if (config.demand_mix === "legacy") config.high_share = get("#high-share").valueAsNumber / 100;
  const body = {config,strategy,pickers:get("#pickers").valueAsNumber,seed:get("#seed").valueAsNumber};
  for (const [key,id] of Object.entries(files)) {
    const file = get("#"+id).files[0];
    if (!file) continue;
    if (file.size > 1300000) throw new Error("Выберите CSV размером до 1,3 МБ.");
    body[key] = await file.text();
    if (seq !== request) return null;
  }
  return body;
}

function showMix(counts) {
  const total = counts.reduce((a,b) => a+b,0);
  const shares = counts.map(n => total ? n / total * 100 : 0);
  const bars = shares.map((n,i) => '<i style="width:'+n+'%;background:'+mixColors[i]+'"></i>').join("");
  const legend = shares.map((n,i) => '<span><i class="dot" style="background:'+mixColors[i]+'"></i>Я'+(i+1)+
    ' · '+n.toLocaleString("ru-RU",{maximumFractionDigits:1})+'%</span>').join("");
  get("#mix-box").innerHTML = '<strong>Фактическая доля единиц по ярусам</strong>'+
    '<div class="mix-track" aria-hidden="true">'+bars+'</div><div class="mix-key">'+legend+'</div>';
}

function schedule(resetTime=false, delay=400) {
  clearTimeout(timer);
  controller?.abort();
  const seq = ++request;
  get("#run-error").hidden = true;
  get(".stage").removeAttribute("aria-busy");
  if (!offline) {
    const form = get("#custom-form");
    get("#arrivals_minutes").max = get("#shift_minutes").valueAsNumber || 1440;
    const mixValid = updateDemand();
    const calendarValid = get("#shift_minutes").valueAsNumber * get("#shifts_per_day").valueAsNumber <= 1440;
    if (!mixValid || !calendarValid || !form.checkValidity()) {
      const details = !mixValid ? "Сумма долей трёх ярусов должна равняться 100%." : !calendarValid ?
        "Суммарная длительность смен в день должна быть не больше 24 часов." : "Проверьте значения в полях настроек.";
      message(activeData ? "Показан предыдущий прогон. Проверьте настройки." : details, details);
      return;
    }
    message("Изменения приняты. Подготовка нового расчёта…");
  }
  if (!delay) return run(seq,resetTime);
  timer = setTimeout(() => run(seq,resetTime),delay);
}

async function run(seq, resetTime) {
  const strategy = get("#strategy").value;
  const preset = get("#preset").value;
  const staff = get("#staff").value;
  get("#experiment-preset").value = preset;
  get("#experiment-policy").value = strategy;
  get(".stage").setAttribute("aria-busy","true");
  message("Python рассчитывает модель…");
  controller = new AbortController();
  try {
    const body = await payload(strategy,preset,staff,seq);
    if (!body || seq !== request) return;
    const result = await json("/api/run", {
      method:"POST", headers:{"Content-Type":"application/json"},
      signal:controller.signal, body:JSON.stringify(body)
    });
    if (seq !== request) return;
    const time = resetTime ? 0 : simulator.time;
    activeData = result;
    simulator.set(result);
    if (time) simulator.seek(Math.min(time,result.horizon));
    showMix(result.tier_units);
    get("#single-results").innerHTML = singleResults(result,setup.strategies);
    get("#scenario-note").textContent = result.source === "csv" ? "Поток заказов из загруженного CSV." :
      offline ? setup.presets[preset].note : "Шаблон «" + setup.presets[preset].label + "». Текущие значения применены к прогону.";
    if (!offline) {
      const ms = result.calculation_ms;
      const elapsed = ms >= 1000 ? (ms/1000).toLocaleString("ru-RU",{maximumFractionDigits:2})+" с" : ms+" мс";
      message("Расчёт Python завершён за "+elapsed+". План и итоги обновлены.");
    }
  } catch (error) {
    if (seq !== request || error.name === "AbortError") return;
    get("#run-error").textContent = error.message + (activeData ? " На плане показан предыдущий успешный прогон." : "");
    get("#run-error").hidden = false;
    message("Расчёт не завершён.",error.message);
  } finally {
    if (seq === request) get(".stage").removeAttribute("aria-busy");
  }
}

async function updateExperiments() {
  const output = get("#experiment-results");
  try {
    experiments ??= await json("/api/experiments");
    const preset = get("#experiment-preset").value;
    const strategy = get("#experiment-policy").value;
    get("#experiment-note").textContent = "Базовая серия курсовой без перерывов и поломок. По " + experiments.metadata.replications +
      " смен на комбинацию. Текущие параметры учитываются в разделе «Итоги этого прогона».";
    output.innerHTML = showExperiments(experiments,setup,preset,strategy);
  } catch (error) {
    output.textContent = error.message;
  }
}

function navigate() {
  const page = location.hash === "#experiments" ? "experiments" : "simulation";
  for (const node of document.querySelectorAll("nav a[data-page]")) {
    if (node.dataset.page === page) node.setAttribute("aria-current","page");
    else node.removeAttribute("aria-current");
  }
  get("#page-simulation").hidden = page !== "simulation";
  get("#page-experiments").hidden = page !== "experiments";
  if (page === "experiments") {
    simulator?.pause();
    if (setup) updateExperiments();
  }
}

async function start() {
  navigate();
  try {
    setup = await json("/api/bootstrap");
    simulator = new Simulator(setup.hubs);
    for (const selector of ["#preset","#experiment-preset"]) {
      options(selector,Object.fromEntries(Object.entries(setup.presets).map(([k,v]) => [k,v.label])));
      get(selector).value = "shift";
    }
    for (const selector of ["#strategy","#experiment-policy"]) {
      options(selector,setup.strategies);
      get(selector).value = "all_risk";
    }
    options("#staff",setup.staff);
    for (const selector of ["#preset","#staff"]) get(selector).onchange = () => {
      if (!offline) populate(presetConfig());
      schedule(true,0);
    };
    get("#strategy").onchange = () => schedule(false,0);
    get("#experiment-preset").onchange = updateExperiments;
    get("#experiment-policy").onchange = updateExperiments;
    get("#to-experiment").onclick = () => {
      get("#experiment-preset").value = get("#preset").value;
      get("#experiment-policy").value = get("#strategy").value;
    };
    if (!offline) {
      addFields();
      populate(presetConfig());
      get("#live-controls").hidden = false;
      get("#week-run").onclick = () => {
        get("#work_days").value = 5;
        schedule(true,0);
      };
      get("#open-settings").onclick = event => {
        event.preventDefault();
        get("#custom-panel").open = true;
        get("#custom-panel").scrollIntoView({block:"start"});
      };
      for (const id of ["pickers",...Object.keys(quickFields)]) get("#"+id).oninput = () => schedule();
      get("#custom-form").oninput = event => {
        if (event.target.type === "file") return;
        if (event.target.id === "demand-mix" && event.target.value !== "custom") {
          const weights = setup.demand_mixes[event.target.value];
          if (weights) tierIds.forEach((id,i) => { get("#"+id).value = weights[i]*100; });
        }
        schedule();
      };
      for (const id of Object.values(files)) get("#"+id).onchange = () => schedule(false,0);
      get("#custom-form").onsubmit = event => {
        event.preventDefault();
        schedule(false,0);
      };
      get("#clear-files").onclick = () => {
        for (const id of Object.values(files)) get("#"+id).value = "";
        schedule(false,0);
      };
      get("#reset-config").onclick = () => {
        for (const id of Object.values(files)) get("#"+id).value = "";
        populate(presetConfig());
        schedule(true,0);
      };
    }
    navigate();
    await schedule(true,0);
  } catch (error) {
    get("#run-error").textContent = error.message;
    get("#run-error").hidden = false;
  }
}

window.addEventListener("hashchange",navigate);
start();


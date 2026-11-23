const pct = value => value === null ? "—" : (100*value).toLocaleString("ru-RU",{maximumFractionDigits:1})+"%";
const pp = value => (value > 0 ? "+" : "") + (100*value).toLocaleString("ru-RU",{maximumFractionDigits:1});

export function singleResults(data, labels) {
  const minutes = value => value.toLocaleString("ru-RU",{maximumFractionDigits:1});
  const interruptions = data.metrics.breaks === undefined ? "" : '<p class="muted">Перерывы — ' +
    data.metrics.breaks + ' (' + minutes(data.metrics.break_min) + ' чел.-мин). Поломки — ' +
    data.metrics.failures + ' (' + minutes(data.metrics.repair_min) + ' мин ремонта суммарно).</p>';
  const rows = Object.entries(data.comparisons).map(([key,m]) =>
    '<tr class="'+(key===data.strategy?'selected':'')+'"><td>'+labels[key]+'</td><td>'+pct(m.otd)+
    '</td><td>'+m.late+'</td><td>'+m.unfinished+'</td><td>'+m.switches+'</td></tr>').join("");
  return '<div class="table-scroll"><table><thead><tr><th>Стратегия</th><th>В срок</th><th>Просрочено</th>'+
    '<th>Не завершено</th><th>Переходы</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
    '<p class="muted">Для выбранной стратегии на момент срока: в ожидании волны — '+data.metrics.missed_intake+
    ', на отборе или в накопителе — '+data.metrics.missed_pick+', на упаковке или в её очереди — '+data.metrics.missed_pack+'.</p>' +
    interruptions;
}

export function showExperiments(data, setup, preset, strategy) {
  const blocks = data.blocks.filter(block => block.preset === preset);
  const base = blocks.find(block => block.variant === "base");
  const other = blocks.map(block => {
    const result = block.policies[strategy];
    const delta = result.vs_base;
    const resources = block.staff.pickers+" / "+block.staff.lifts+" / "+block.staff.packers;
    const interval = pp(delta.lo)+" … "+pp(delta.hi);
    return '<tr><td>'+setup.staff[block.variant]+'</td><td>'+resources+'</td>'+
      '<td><strong>'+pct(result.otd.mean)+'</strong></td><td class="'+(delta.mean >= 0 ? 'resource-positive' : 'resource-negative')+
      '">'+(block.variant==="base" ? "—" : pp(delta.mean))+'</td><td>'+(block.variant==="base" ? "—" : interval)+'</td></tr>';
  }).join("");
  const bars = Object.entries(base.policies).map(([name,p]) =>
    '<div class="bar-row"><span>'+setup.strategies[name]+'</span><span class="bar-track" aria-hidden="true"><i style="width:'+
    (p.otd.mean*100)+'%"></i></span><strong>'+pct(p.otd.mean)+'</strong></div>').join("");
  const metrics = base.policies[strategy].metrics;
  const flexible = base.policies[strategy].vs_one;
  const one = n => n.toLocaleString("ru-RU",{maximumFractionDigits:1});
  const badge = n => n.toLocaleString("ru-RU",{maximumFractionDigits:0});
  const waits = [["Наземные маршруты",metrics.avg_ground_q],["Высотные маршруты",metrics.avg_high_q],
                 ["Заказы на упаковку",metrics.avg_pack_q]].map(([label,n]) =>
    '<tr><td>'+label+'</td><td>'+one(n)+'</td></tr>').join("");
  return '<div class="results-card"><h2>Что дают дополнительные ресурсы</h2>'+
    '<p class="muted">Ресурсы по порядку — комплектовщики, подъёмники, упаковщики. Изменение измерено в процентных пунктах.</p>'+
    '<div class="table-scroll"><table><thead><tr><th>Вариант</th><th>Ресурсы</th><th>В срок</th><th>Δ, п.п.</th><th>95% ДИ для Δ</th>'+
    '</tr></thead><tbody>'+other+'</tbody></table></div></div>'+
    '<div class="experiment-layout"><div class="results-card"><h2>Стратегии при исходных ресурсах</h2>'+bars+
    (flexible ? '<p class="muted">Все гибкие против одного гибкого при том же правиле: '+pp(flexible.mean)+
      ' п.п. (95% ДИ '+pp(flexible.lo)+' … '+pp(flexible.hi)+').</p>' : '')+
    '</div><div class="results-card"><h2>Средние очереди</h2><div class="table-scroll"><table>'+
    '<thead><tr><th>Участок</th><th>В очереди</th></tr></thead><tbody>'+waits+'</tbody></table></div>'+
    '<p class="muted">При исходных ресурсах в одной смене пропущено в среднем '+badge(metrics.late)+' сроков. '+
    'На отборе и в накопителе — '+badge(metrics.missed_pick)+', на упаковке и в её очереди — '+badge(metrics.missed_pack)+'.</p>'+
    '</div></div>';
}


(() => {
  const data = globalThis.qdiiReturns ?? {};
  const period = document.querySelector('#return-period');
  const palette = [
    '#007d74', '#4365c4', '#b34452', '#91651f', '#7c479f', '#236f9d',
    '#ad641e', '#317749', '#a83574', '#606732', '#6359a5', '#b46567',
    '#227c8b', '#707135', '#a14c2a', '#44578f', '#337851', '#8d4662',
  ];
  const benchmarkNames = {SP500TR: '标普500总回报指数', XNDX: '纳斯达克100总回报指数'};
  const day = 86400000;

  function normalized(history, start) {
    const points = history.filter(([date]) => Date.parse(date) >= start);
    if (points.length < 2) return [];
    const base = points[0][1];
    return points.map(([date, value]) => [Date.parse(date), (value / base - 1) * 100]);
  }

  function hideHover(chart) {
    chart.tooltip.hidden = true;
    chart.crosshair.hidden = true;
    chart.hoveredDate = null;
  }

  function showHover(chart, event) {
    if (!chart.plot) return;
    const {left, right, upper, lower, start, end, x, dates, series} = chart.plot;
    const bounds = chart.canvas.getBoundingClientRect();
    const cursor = event.clientX - bounds.left;
    const height = event.clientY - bounds.top;
    if (cursor < left || cursor > right || height < upper || height > lower) {
      hideHover(chart);
      return;
    }
    const time = start + (cursor - left) / (right - left) * (end - start);
    const nearest = dates.reduce((best, date) =>
      Math.abs(date - time) < Math.abs(best - time) ? date : best, dates[0]);
    if (nearest === chart.hoveredDate) return;
    chart.hoveredDate = nearest;

    const date = new Date(nearest).toISOString().slice(0, 10);
    const heading = chart.tooltip.querySelector('time');
    heading.dateTime = date;
    heading.textContent = date;
    const entries = document.createDocumentFragment();
    for (const {name, code, color, values} of series) {
      const label = document.createElement('dt');
      label.textContent = code ? `${name} · ${code}` : name;
      label.style.setProperty('--series-color', color);
      const value = document.createElement('dd');
      const result = values.get(nearest);
      value.textContent = result === undefined ? '—' : `${result.toFixed(2)}%`;
      entries.append(label, value);
    }
    chart.tooltip.querySelector('dl').replaceChildren(entries);
    chart.tooltip.hidden = false;
    chart.crosshair.hidden = false;
    const line = x(nearest);
    chart.crosshair.style.left = `${line}px`;
    const popupWidth = chart.tooltip.offsetWidth;
    const position = line + 12 + popupWidth <= bounds.width ? line + 12 : line - popupWidth - 12;
    chart.tooltip.style.left = `${Math.max(0, position)}px`;
  }

  function draw(chart) {
    const {canvas, status, series, firstFundDate} = chart;
    chart.plot = null;
    hideHover(chart);
    const reference = series[0].history;
    const end = Date.parse(reference.at(-1)?.[0]);
    const days = Number(period.value);
    const start = days ? end - days * day : Date.parse(firstFundDate ?? reference[0]?.[0]);
    const selected = series
      .filter(item => item.input.checked)
      .map(item => ({...item, points: normalized(item.history, start)}));
    const visible = selected.filter(item => item.points.length);

    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const scale = devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    if (!visible.length) {
      status.textContent = !reference.length ? '暂无收益数据'
        : series.some(item => item.input.checked) ? '所选标的在此时段暂无足够数据' : '勾选标的以查看收益';
      return;
    }

    let low = 0;
    let high = 0;
    for (const {points} of visible) {
      for (const [, value] of points) {
        low = Math.min(low, value);
        high = Math.max(high, value);
      }
    }
    const step = Math.max((high - low) / 4, 0.1);
    const magnitude = 10 ** Math.floor(Math.log10(step));
    const tick = [1, 2, 5, 10].find(n => n * magnitude >= step) * magnitude;
    const bottom = Math.floor(low / tick) * tick;
    const top = Math.max(Math.ceil(high / tick) * tick, bottom + tick);
    const left = 53;
    const right = width - 15;
    const upper = 12;
    const lower = height - 27;
    const x = time => left + (time - start) / Math.max(end - start, day) * (right - left);
    const y = value => lower - (value - bottom) / (top - bottom) * (lower - upper);

    ctx.font = '11px -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif';
    ctx.fillStyle = '#7b8880';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (let i = 0; i <= Math.round((top - bottom) / tick); i++) {
      const value = bottom + i * tick;
      const row = y(value);
      ctx.strokeStyle = Math.abs(value) < tick / 100 ? '#aebea4' : '#dfe5db';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(left, row);
      ctx.lineTo(right, row);
      ctx.stroke();
      ctx.fillText(`${Number(value.toFixed(1))}%`, left - 7, row);
    }
    const ticks = width < 360 ? 2 : 3;
    for (let i = 0; i <= ticks; i++) {
      const time = start + (end - start) * (i / ticks);
      const date = new Date(time).toISOString().slice(0, 10);
      ctx.textAlign = i === 0 ? 'left' : i === ticks ? 'right' : 'center';
      ctx.fillText(days && days <= 180 ? date.slice(5) : date.slice(0, 7), x(time), lower + 16);
    }

    for (const item of visible) {
      ctx.strokeStyle = item.color;
      ctx.lineWidth = item.reference ? 2.2 : 1.55;
      ctx.lineJoin = 'round';
      ctx.setLineDash(item.reference ? [5, 4] : []);
      ctx.beginPath();
      item.points.forEach(([time, value], index) => {
        if (index === 0) ctx.moveTo(x(time), y(value));
        else ctx.lineTo(x(time), y(value));
      });
      ctx.stroke();
    }
    status.textContent = `${visible.length} 条收益曲线 · 基准截至 ${reference.at(-1)[0]}`;
    chart.plot = {
      left, right, upper, lower, start, end, x,
      dates: [...new Set(visible.flatMap(item => item.points.map(([date]) => date)))].sort((a, b) => a - b),
      series: selected.map(item => ({...item, values: new Map(item.points)})),
    };
  }

  const charts = [...document.querySelectorAll('[data-return-index]')].map(card => {
    const symbol = card.dataset.returnIndex;
    const group = data[symbol] ?? {benchmark: [], funds: []};
    const series = [
      {history: group.benchmark, name: benchmarkNames[symbol], color: '#214a41', reference: true},
      ...group.funds.map((fund, index) => ({...fund, color: palette[index % palette.length]})),
    ];
    const firstFundDate = group.funds.flatMap(fund => fund.history.slice(0, 1).map(([date]) => date)).sort()[0];
    const chart = {canvas: card.querySelector('canvas'), status: card.querySelector('.return-status'),
      tooltip: card.querySelector('.return-tooltip'), crosshair: card.querySelector('.return-crosshair'),
      series, firstFundDate};
    chart.canvas.addEventListener('pointermove', event => showHover(chart, event));
    chart.canvas.addEventListener('pointerleave', () => hideHover(chart));
    const options = card.querySelector('.return-options');
    for (const item of series) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.checked = true;
      input.addEventListener('change', () => draw(chart));
      item.input = input;
      const swatch = document.createElement('span');
      swatch.className = item.reference ? 'return-swatch reference' : 'return-swatch';
      swatch.style.color = item.color;
      swatch.setAttribute('aria-hidden', 'true');
      const text = document.createElement('span');
      text.textContent = [item.name, item.code, item.history.length < 2 ? '暂无数据' : ''].filter(Boolean).join(' · ');
      label.append(input, swatch, text);
      options.append(label);
    }
    const observer = new ResizeObserver(() => draw(chart));
    observer.observe(chart.canvas);
    return chart;
  });
  period.addEventListener('change', () => charts.forEach(draw));
  charts.forEach(draw);
})();

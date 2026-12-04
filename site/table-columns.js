const TWO_LINE_HEADERS = new Set(['美国仓位或底层']);

const measure = document.createElement('div');
measure.className = 'table-cell-measure';
measure.setAttribute('aria-hidden', 'true');
document.body.append(measure);

function widthForLines(contents, maxLines) {
  const samples = contents.map(content => {
    const sample = content.cloneNode(true);
    sample.style.fontWeight = getComputedStyle(content).fontWeight;
    return sample;
  });
  measure.replaceChildren(...samples);
  measure.style.width = 'max-content';

  const maxHeight = Math.ceil(maxLines * parseFloat(getComputedStyle(samples[0]).lineHeight) + 1);
  let minWidth = 0;
  let maxWidth = Math.ceil(measure.getBoundingClientRect().width);

  // Find the narrowest width that fits every cell in the column within maxLines.
  while (minWidth < maxWidth) {
    const width = Math.floor((minWidth + maxWidth) / 2);
    measure.style.width = `${width}px`;
    if (samples.every(sample => sample.scrollHeight <= maxHeight)) {
      maxWidth = width;
    } else {
      minWidth = width + 1;
    }
  }
  return maxWidth;
}

for (const table of document.querySelectorAll('main table')) {
  const headerCells = table.tHead?.rows[0]?.cells ?? [];
  const columns = [];
  const occupied = [];

  for (let r = 0; r < table.rows.length; r++) {
    const row = table.rows[r];
    occupied[r] ??= [];
    let col = 0;
    for (const cell of row.cells) {
      while (occupied[r][col]) col++;
      const rowSpan = cell.rowSpan || 1;
      const colSpan = cell.colSpan || 1;
      for (let dr = 0; dr < rowSpan; dr++) {
        occupied[r + dr] ??= [];
        for (let dc = 0; dc < colSpan; dc++) {
          occupied[r + dr][col + dc] = true;
        }
      }
      const content = cell.firstElementChild;
      if (content?.classList.contains('table-cell-content')) {
        (columns[col] ??= []).push(content);
      }
      col += colSpan;
    }
  }

  for (let index = 0; index < columns.length; index++) {
    const contents = columns[index];
    if (!contents) continue;
    const headerText = headerCells[index]?.textContent.trim() ?? '';
    if (TWO_LINE_HEADERS.has(headerText)) {
      const width = widthForLines(contents, 2);
      for (const content of contents) {
        content.style.minWidth = `${width}px`;
      }
    } else {
      for (const content of contents) {
        content.classList.add('cell-single-line');
      }
    }
  }
}

measure.remove();

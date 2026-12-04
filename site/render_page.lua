function Header(heading)
  if not pandoc.utils.stringify(heading.content):match("^%d") then
    heading.classes:insert("unlisted")
  end
  return heading
end

local function trim(text)
  return (text:gsub("^%s+", ""):gsub("%s+$", ""))
end

local function wrap_cell(cell, classes)
  cell.contents = {pandoc.Div(cell.contents, pandoc.Attr("", classes))}
end

local function transform_table(tbl, drop_category_col)
  if drop_category_col and #tbl.head.rows > 0 and #tbl.head.rows[1].cells > 0 then
    local first_header = trim(pandoc.utils.stringify(tbl.head.rows[1].cells[1].contents))
    if first_header == "分类" then
      table.remove(tbl.colspecs, 1)
      for _, row in ipairs(tbl.head.rows) do
        table.remove(row.cells, 1)
      end
      for _, body in ipairs(tbl.bodies) do
        for _, row in ipairs(body.head) do
          table.remove(row.cells, 1)
        end
        for _, row in ipairs(body.body) do
          table.remove(row.cells, 1)
        end
      end
      for _, row in ipairs(tbl.foot.rows) do
        table.remove(row.cells, 1)
      end
    end
  end

  local headers = {}
  for _, row in ipairs(tbl.head.rows) do
    for idx, cell in ipairs(row.cells) do
      headers[idx] = trim(pandoc.utils.stringify(cell.contents))
      wrap_cell(cell, {"table-cell-content"})
    end
  end

  local has_category_col = headers[1] == "分类"
  local fund_col = nil
  local metric_col = nil
  local limit_col = nil
  for idx, title in ipairs(headers) do
    if title == "基金" then
      fund_col = idx
    elseif title == "近1年年化跟踪误差" then
      metric_col = idx
    elseif title == "日限额（元）" then
      limit_col = idx
    end
  end
  local highlight_col = metric_col or limit_col

  local function process_rows(rows)
    -- 1. 包裹单元格内容并记录分类列文本
    local keys = {}
    for row_idx, row in ipairs(rows) do
      for col_idx, cell in ipairs(row.cells) do
        local classes = {"table-cell-content"}
        if col_idx == 1 and has_category_col then
          keys[row_idx] = trim(pandoc.utils.stringify(cell.contents))
          table.insert(classes, "cell-category")
        elseif col_idx == fund_col then
          table.insert(classes, "cell-fund-name")
        elseif col_idx == highlight_col then
          table.insert(classes, "cell-metric-highlight")
        end
        wrap_cell(cell, classes)
      end
    end

    -- 2. 合并相邻行相同的分类单元格（rowspan）
    if has_category_col and #rows > 1 then
      local i = 1
      while i <= #rows do
        local key = keys[i]
        local j = i + 1
        while j <= #rows and key and key ~= "" and keys[j] == key do
          j = j + 1
        end
        local span = j - i
        if span > 1 then
          rows[i].cells[1].row_span = span
          rows[i].cells[1].attr = pandoc.Attr("", {"merged-category"})
          for k = i + 1, j - 1 do
            table.remove(rows[k].cells, 1)
          end
        end
        i = j
      end
    end
  end

  for _, body in ipairs(tbl.bodies) do
    for _, row in ipairs(body.head) do
      for _, cell in ipairs(row.cells) do
        wrap_cell(cell, {"table-cell-content"})
      end
    end
    process_rows(body.body)
  end

  for _, row in ipairs(tbl.foot.rows) do
    for _, cell in ipairs(row.cells) do
      wrap_cell(cell, {"table-cell-content"})
    end
  end

  return pandoc.Div({tbl}, pandoc.Attr("", {"table-wrap"}))
end

function Pandoc(document)
  local heading = document.blocks[1]
  if heading and heading.t == "Header" and heading.level == 1 then
    document.meta["page-heading"] = pandoc.MetaInlines(heading.content)
    document.meta["page-heading-id"] = heading.identifier
    document.blocks:remove(1)
  end

  local in_ignored_industries = false
  for i, block in ipairs(document.blocks) do
    if block.t == "Header" and block.level == 2 then
      local text = trim(pandoc.utils.stringify(block.content))
      in_ignored_industries = text:find("忽略行业", 1, true) ~= nil
    elseif block.t == "Table" then
      document.blocks[i] = transform_table(block, in_ignored_industries)
    end
  end

  return document
end

#!/usr/bin/env bash
set -euo pipefail

report_path="${1:?传入已核验的 Markdown 清单}"
site_dir="${2:?传入网站输出目录}"
returns_data="${3:-}"
mkdir -p "$site_dir"
cp site/style.css site/table-columns.js "$site_dir/"
options=()
if [[ -n "$returns_data" ]]; then
  cp "$returns_data" "$site_dir/returns-data.js"
  cp site/return-charts.js "$site_dir/"
  options+=(--variable=return-charts:true)
fi
pandoc --from=gfm-raw_html --to=html5 --standalone \
  --template=site/page.html --lua-filter=site/render_page.lua --toc --toc-depth=3 \
  --variable=lang:zh-CN --metadata=pagetitle:qdii \
  --css=style.css "${options[@]}" --output="$site_dir/index.html" "$report_path"

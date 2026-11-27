import { spawn } from 'node:child_process'
import { readFile } from 'node:fs/promises'

const sheets = {
  'skus.csv': '商品尺码',
  'daily_sales.csv': '每日销售',
  'inventory.csv': '当前库存',
  'suppliers.csv': '供应商交期',
}
const python = `import base64, csv, io, json, sys
from openpyxl import load_workbook
payload = json.loads(sys.stdin.buffer.read())
workbook = load_workbook(io.BytesIO(base64.b64decode(payload['template'])))
workbook['批次信息']['A2'] = '2026-11-19'
for filename, title in payload['sheets'].items():
    sheet = workbook[title]
    for row in list(csv.reader(io.StringIO(payload['files'][filename])))[1:]:
        sheet.append(row) # v4 供应商仅三列，直接写入模板。
output = io.BytesIO()
workbook.save(output)
workbook.close()
sys.stdout.buffer.write(output.getvalue())
`

// Fill the actual server template, retaining its headers and four business sheet names.
export async function workbookFromTemplate(pythonPath, template, folder) {
  const files = Object.fromEntries(await Promise.all(Object.keys(sheets).map(async (name) => [name, await readFile(`${folder}/${name}`, 'utf8')])))
  return new Promise((resolve, reject) => {
    const child = spawn(pythonPath, ['-I', '-c', python], { stdio: ['pipe', 'pipe', 'pipe'] })
    const output = []
    child.stdout.on('data', (chunk) => output.push(chunk))
    child.stderr.resume()
    child.on('error', reject)
    child.on('close', (code) => code === 0 ? resolve(Buffer.concat(output)) : reject(new Error(`工作簿构造失败（Python 退出码 ${code}）`)))
    child.stdin.end(JSON.stringify({ template: template.toString('base64'), sheets, files }))
  })
}

export async function uploadWorkbook(page, bytes) {
  await page.getByLabel('选择 Excel 工作簿').setInputFiles({ name: 'import.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: bytes })
}

// 守卫「script setup 的绑定是否覆盖模板用到的每个名字」。
//
// 这条测试来自一次真实事故：把 MapView 的逻辑搬进独立模块后，模板里的 doSearch /
// pickResult 没有一起解构出来，于是点击「搜索」和按 Enter 全部静默无响应——
// 没有报错、没有请求、页面看着完全正常，只有 e2e 才抓到「一句话查没回显」。
//
// 原理：<script setup> 里如果某个标识符不是真正的 setup 绑定，SFC 编译器会把它降级成
// `_ctx.xxx`，运行期去 render proxy 上找；找不到就是 undefined，事件处理器直接失效。
// 所以在编译期扫一遍渲染函数里还有没有 `_ctx.` 就够了，比等线上用户点不动要早得多。
import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse, compileScript, compileTemplate } from 'vue/compiler-sfc'

const SRC = fileURLToPath(new URL('../src', import.meta.url))

// 允许出现的 _ctx 访问：Vue 内置属性（$attrs/$slots 等）与全局白名单
const ALLOWED = new Set(['$attrs', '$slots', '$props', '$emit', '$refs', '$el'])

function vueFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return vueFiles(path)
    return name.endsWith('.vue') ? [path] : []
  })
}

function unresolvedBindings(file) {
  const source = readFileSync(file, 'utf8')
  const { descriptor, errors } = parse(source, { filename: file })
  assert.deepEqual(errors.map(String), [], `${file} 解析失败`)
  if (!descriptor.template || !descriptor.scriptSetup) return []
  const script = compileScript(descriptor, { id: 'binding-check' })
  const template = compileTemplate({
    source: descriptor.template.content,
    filename: file,
    id: 'binding-check',
    compilerOptions: { bindingMetadata: script.bindings },
  })
  const names = new Set()
  for (const match of template.code.matchAll(/_ctx\.([A-Za-z_$][\w$]*)/g)) {
    if (!ALLOWED.has(match[1])) names.add(match[1])
  }
  return [...names]
}

describe('模板绑定完整性', () => {
  const files = vueFiles(SRC)

  it('至少有 5 个单文件组件参与检查（防止路径写错了却「全部通过」）', () => {
    assert.ok(files.length >= 5, `只找到 ${files.length} 个 .vue`)
  })

  it('每个 .vue 的模板标识符都能在 script setup 里找到真实绑定', () => {
    const failures = []
    for (const file of files) {
      const missing = unresolvedBindings(file)
      if (missing.length) failures.push(`${relative(SRC, file)}: ${missing.join(', ')}`)
    }
    assert.deepEqual(failures, [], `模板里有未解析的绑定（运行期会是 undefined）：\n${failures.join('\n')}`)
  })
})

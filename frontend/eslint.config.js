// ESLint 平铺配置（ESLint 9 默认格式）。
//
// 只开「能抓真 bug」的规则，不做风格警察：决赛前把几百条引号/缩进告警塞进 CI，
// 只会让人学会忽略告警。这里的取舍是——未定义变量、重复键、不可达代码、debugger、
// 用 == 比较（JS 类型转换坑）一律报错；未使用变量只报 warn，因为 Vue 模板里
// 用了但脚本里看着像"没用"的绑定很常见，硬报错会逼人写无意义的赋值。
//
// 为什么现在才加：前端此前完全没有静态检查（docs/决赛/CI说明.md 里如实写过这个缺口）。
import js from '@eslint/js'
import globals from 'globals'

export default [
  {
    // .vue 不进这里：解析 SFC 要额外的 vue-eslint-parser，收益是模板里的表达式，
// 而模板绑定完整性已由 tests/templateBindings.test.js 编译期断言覆盖（更严格）。
// 不检查构建产物、依赖、以及 Playwright 的失败截图/录屏
    ignores: ['dist/**', 'node_modules/**', 'test-results/**', 'playwright-report/**',
      // scripts/ 是本机截图/探测用的临时 node 脚本（不进仓库），跑在 Node 里、
      // 直连线上站点取数，不参与应用构建，套浏览器 globals 只会报 console 未定义。
      'scripts/**'],
  },
  js.configs.recommended,
  {
    files: ['src/**/*.js'],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: { ...globals.browser },
    },
    rules: {
      // 中文注释里出现全角标点不该被当成错误，这些都是「真 bug」类规则
      'no-undef': 'error',
      'no-dupe-keys': 'error',
      'no-dupe-else-if': 'error',
      'no-unreachable': 'error',
      'no-constant-condition': ['error', { checkLoops: false }],
      'no-debugger': 'error',
      eqeqeq: ['error', 'smart'],
      'no-unused-vars': ['warn', { args: 'after-used', ignoreRestSiblings: true }],
      'no-empty': ['warn', { allowEmptyCatch: true }],
    },
  },
  {
    files: ['tests/**/*.js', 'tests-e2e/**/*.js', '*.config.js'],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: { ...globals.node, ...globals.browser },
    },
    rules: {
      'no-unused-vars': ['warn', { args: 'after-used', ignoreRestSiblings: true }],
    },
  },
]

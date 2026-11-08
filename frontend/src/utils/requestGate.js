// 请求门闩：为每个异步请求分配单调递增序号，组件据此丢弃过期响应。
// next()        开启一个新请求并返回其序号，同时让之前所有在途请求失效
// invalidate()  让当前所有在途请求失效（如组件卸载 / 关闭面板），不开启新请求
// current()     返回当前序号
// isCurrent(s)  判断给定序号是否仍是最新
export function createRequestGate() {
  let seq = 0
  return {
    next() {
      seq += 1
      return seq
    },
    invalidate() {
      seq += 1
      return seq
    },
    current() {
      return seq
    },
    isCurrent(s) {
      return s === seq
    },
  }
}

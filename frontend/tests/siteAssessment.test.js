import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
  summarizeBoxSelection,
  scoreSitePotential,
  POTENTIAL_WEIGHTS,
  summarizeNearbyCommunities,
  buildBoxAssessmentCsv,
  formatAssessmentBrief,
  buildPrintableReportHtml,
} from '../src/utils/siteAssessment.js'

describe('B 端片区选址快评（siteAssessment）', () => {
  it('框内有小区但无银行时识别为「网点空白片区」', () => {
    const s = summarizeBoxSelection([], [
      { id: 1, name: '星河小区', avg_price: 60000, built_year: 2016 },
      { id: 2, name: '海岸城花园', avg_price: 80000, built_year: 2012 },
    ])
    assert.equal(s.bankCount, 0)
    assert.equal(s.communityCount, 2)
    assert.equal(s.avgPrice, 70000)
    assert.equal(s.avgBuiltYear, 2014)
    assert.equal(s.communityPerBank, null)
    assert.equal(s.diagnosis.code, 'blank')
  })

  it('小区/网点 >= 3 识别为「高潜低饱和片区」并统计竞对品牌', () => {
    const banks = [{ id: 1, name: '招商银行科技园支行', bank_type: '招商银行' }]
    const comms = [
      { id: 1, name: 'A苑', avg_price: 50000, built_year: 2010 },
      { id: 2, name: 'B苑', avg_price: 70000, built_year: 2018 },
      { id: 3, name: 'C苑', avg_price: 60000, built_year: 2014 },
    ]
    const s = summarizeBoxSelection(banks, comms)
    assert.equal(s.brandCount, 1)
    assert.equal(s.topBrands[0].name, '招商银行')
    assert.equal(s.communityPerBank, 3)
    assert.equal(s.medianPrice, 60000)
    assert.equal(s.diagnosis.code, 'opportunity')
  })

  it('小区/网点 <= 1 识别为「竞对密集区」', () => {
    const banks = [
      { id: 1, name: '中国银行福田支行', bank_type: '中国银行' },
      { id: 2, name: '建设银行福田支行', bank_type: '建设银行' },
    ]
    const comms = [{ id: 1, name: '中心花园', avg_price: 90000 }]
    const s = summarizeBoxSelection(banks, comms)
    assert.equal(s.brandCount, 2)
    assert.equal(s.communityPerBank, 0.5)
    assert.equal(s.diagnosis.code, 'saturated')
  })

  it('潜力评分：三因子齐全时按 45/35/20 加权且拆解可复算', () => {
    assert.deepEqual({ ...POTENTIAL_WEIGHTS }, { supply: 0.45, price: 0.35, competition: 0.20 })
    // 1 家银行、3 个小区、均价等于全市均价 → 供给满分、消费力 66.7、竞对单品牌 0 分
    const banks = [{ id: 1, name: '招商银行科技园支行', bank_type: '招商银行' }]
    const comms = [
      { id: 1, avg_price: 60000 }, { id: 2, avg_price: 60000 }, { id: 3, avg_price: 60000 },
    ]
    const s = summarizeBoxSelection(banks, comms)
    const p = scoreSitePotential(s, { cityCommunityPerBank: 1.5, cityAvgPrice: 60000 })
    assert.equal(p.redistributed, false)
    assert.equal(p.factors.supply.score, 100)        // 3/1.5*50=100
    assert.equal(p.factors.price.score, 67)          // (60000/60000)/1.5*100=66.7→67
    assert.equal(p.factors.competition.score, 0)     // HHI=1 → 0
    assert.equal(p.factors.competition.hhi, 1)
    const expected = Math.round(100 * 0.45 + 66.6667 * 0.35 + 0 * 0.20)
    assert.equal(p.total, expected)
  })

  it('潜力评分：无均价时该项权重重分配，不按 0 分冒充', () => {
    // 9 城种子小区 avg_price 为 NULL：消费力项不参与，供给/竞对按 45:20 归一。
    const banks = [{ id: 1, name: 'A银行', bank_type: 'A银行' }]
    const comms = [{ id: 1, avg_price: null }, { id: 2, avg_price: null }]
    const s = summarizeBoxSelection(banks, comms)
    const p = scoreSitePotential(s, { cityCommunityPerBank: 1, cityAvgPrice: 60000 })
    assert.equal(p.factors.price.score, null)
    assert.equal(p.redistributed, true)
    // 供给=min(2/1*50,100)=100，竞对=0；权重 45:20 归一 → 100*0.45/0.65 ≈ 69
    const expected = Math.round(100 * (0.45 / 0.65))
    assert.equal(p.total, expected)
    assert.ok(p.total > 0) // 供给项撑起总分，而非被缺失的 0 分拖成 0
  })

  it('潜力评分：网点空白片区供给满分，竞对无风险', () => {
    const s = summarizeBoxSelection([], [
      { id: 1, avg_price: 80000 }, { id: 2, avg_price: 90000 },
    ])
    const p = scoreSitePotential(s, { cityCommunityPerBank: 1.2, cityAvgPrice: 60000 })
    assert.equal(p.factors.supply.score, 100)
    assert.equal(p.factors.competition.score, 100)
    assert.ok(p.total >= 90)
  })

  it('潜力评分：HHI 基于完整品牌分布（超过展示的 top4）', () => {
    // 6 家银行分属 6 个品牌 → HHI=1/6≈0.167，分散度高；topBrands 只展示前 4 不能算。
    const banks = ['A', 'B', 'C', 'D', 'E', 'F'].map((n, i) => ({
      id: i, name: `${n}银行支行`, bank_type: `${n}银行`,
    }))
    const s = summarizeBoxSelection(banks, [{ id: 1, avg_price: 60000 }])
    assert.ok(Math.abs(s.hhi - 1 / 6) < 0.002)
    const p = scoreSitePotential(s, { cityCommunityPerBank: 0.2, cityAvgPrice: 60000 })
    assert.ok(p.factors.competition.score > 95)
  })

  it('潜力评分：空样本返回 null', () => {
    const s = summarizeBoxSelection([], [])
    assert.equal(scoreSitePotential(s, {}), null)
  })

  it('网点周边客群摘要正确聚合均价、年代与最近距离', () => {
    const res = summarizeNearbyCommunities([
      { id: 1, avg_price: 55000, built_year: 2008, distance: 320 },
      { id: 2, avg_price: 75000, built_year: 2016, distance: 680 },
      { id: 3, avg_price: null, built_year: null, distance: 910 },
    ])
    assert.equal(res.count, 3)
    assert.equal(res.pricedCount, 2)
    assert.equal(res.avgPrice, 65000)
    assert.equal(res.avgBuiltYear, 2012)
    assert.equal(res.nearestM, 320)
  })

  it('导出的选址快评 CSV 带 BOM 且防公式注入', () => {
    const banks = [{ id: 1, name: '=HYPERLINK("x")', district: '南山区', bank_type: '招商银行', address: '科技路1号', lng: 113.9, lat: 22.5 }]
    const comms = [{ id: 2, name: '示范小区', district: '南山区', built_year: 2018, avg_price: 68000, address: '科苑路2号', lng: 113.9, lat: 22.5 }]
    const s = summarizeBoxSelection(banks, comms)
    const csv = buildBoxAssessmentCsv(s, banks, comms, '深圳市')
    assert.ok(csv.startsWith('\uFEFF'))
    assert.ok(csv.includes('片区选址快评摘要'))
    assert.ok(csv.includes("'=HYPERLINK"))
    assert.ok(csv.includes('示范小区'))
  })

  it('生成可发工作群的结构化调研简报', () => {
    const s = summarizeBoxSelection(
      [{ id: 1, name: '招商银行南山支行', bank_type: '招商银行' }],
      [{ id: 1, name: '科技园小区', avg_price: 75000, built_year: 2015 }],
    )
    const brief = formatAssessmentBrief(s, {
      title: '意向选点 1km 商圈简报',
      city: '深圳市',
      lng: 113.94,
      lat: 22.54,
      radiusM: 1000,
    })
    assert.ok(brief.includes('意向选点 1km 商圈简报'))
    assert.ok(brief.includes('1.0km'))
    assert.ok(brief.includes('招商银行(1)'))
    assert.ok(brief.includes('7.50 万/㎡'))
  })

  it('生成可打印 HTML 评估单并对用户输入严格转义（防 XSS）', () => {
    const banks = [{ id: 1, name: '<script>alert(1)</script>', bank_type: '中国银行', district: '福田区', distance: 120 }]
    const comms = [{ id: 2, name: '阳光花园', district: '福田区', avg_price: 60000, built_year: 2012, distance: 350 }]
    const s = summarizeBoxSelection(banks, comms)
    const html = buildPrintableReportHtml(s, banks, comms, { city: '深圳市', radiusM: 1000, lng: 114.05, lat: 22.54 })
    assert.ok(!html.includes('<script>alert(1)</script>'))
    assert.ok(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'))
    assert.ok(html.includes('阳光花园'))
  })
})

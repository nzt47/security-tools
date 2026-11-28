/**
 * BuildStamp —— 构建时间小徽标（2026-11-28 移回顶栏右侧；版本已在品牌「云枢工作台 v3」上）
 * ------------------------------------------------------------------
 * 【Why】前端修复上线后，未刷新的页面会一直执行旧 bundle，看起来像"改了没用/还是老问题"。
 * 有构建戳即可一眼确认（悬浮显示完整 ISO 时间与强制刷新提示）。
 * 【位置沿革】2026-11-21 曾移到导航栏页脚；2026-11-28 按 Owner 要求回到顶栏右侧，
 * 与"云枢工作台 v3"品牌同一行，导航栏页脚不再有应用身份文字。
 */

export default function BuildStamp() {
  const iso = typeof __YUNSHU_BUILD__ === 'string' ? __YUNSHU_BUILD__ : ''
  if (!iso) return null
  const d = new Date(iso)
  const label = Number.isNaN(d.getTime())
    ? iso
    : `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  return (
    <span className="wb-build-stamp" title={`当前页面构建于 ${iso}；若与最新构建不符请强制刷新（Ctrl+F5）`}>
      build {label}
    </span>
  )
}

/**
 * 带走 / 自复制（2026-12-06 收窄）
 * ------------------------------------------------------------------
 * 本视图只回答一件事：**把整套云枢带走**——内容目录 + 两张构建卡 + 共享的离线依赖来源。
 * 分身身份（bundle 种子 / 导入 / 离线运行 / 三种包对照）已搬到「分身」视图底部
 * （SubagentBundlePanels）；页内 key 不变，深链 ?panel=workshop/agents 照旧。
 */
import { SectionTitle } from '../components/ui'
import TakeawayPacks from '@/components/TakeawayPacks'

export default function WorkshopReplicate() {
  return (
    <div className="p-6">
      <SectionTitle
        title="带走 / 自复制"
        description="内容目录 + 两张构建卡；离线依赖来源两种包都用。分身身份与 bundle 种子在「分身」视图"
      />
      <TakeawayPacks />
      <p className="mt-3 text-micro text-slate-600">
        只搬一个分身的身份/装配？到「分身」视图底部的「分身身份与运行」（bundle 种子 / 导入 / 离线运行 / 三种包对照）。
      </p>
    </div>
  )
}

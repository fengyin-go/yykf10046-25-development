<template>
  <section class="page scenario-page" data-testid="scenario-page">
    <header class="page-head">
      <div>
        <h2>重训空集接续台</h2>
        <p class="page-desc">
          按「确认重训 → 执行器领候选 → 撤销唯一合格标注 → 回执失败/补交 → 签收与登记闸门 →
          拒绝凭单 → 补样待办 → 在线推理 → 补样恢复 → 新模型放行」的完整剧本操作，所有证据实时来自后端。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="scenario-auto-run" type="button" :disabled="busy" @click="runScript">
          {{ busy ? '执行中…' : '一键按剧本演练' }}
        </button>
        <button class="btn" data-testid="scenario-reload" type="button" @click="reload">刷新状态</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card" data-testid="online-model-card">
        <span class="stat-label">当前在线模型（业务请求仍在）</span>
        <strong class="stat-value">{{ onlineModel?.['版本号'] ?? '—' }}</strong>
        <span class="stat-sub">{{ onlineModel?.['登记编号'] ?? '未加载' }} · {{ onlineModel?.status ?? '' }}</span>
      </article>
      <article class="stat-card" data-testid="app-pool-card">
        <span class="stat-label">{{ selectedApp?.['申请编号'] }} 合格标注</span>
        <strong class="stat-value">{{ detail?.qualified_count ?? '—' }}</strong>
        <span class="stat-sub">{{ detail?.detail_text ?? '加载中…' }}</span>
      </article>
      <article class="stat-card" data-testid="voucher-card-summary">
        <span class="stat-label">重训拒绝凭单</span>
        <strong class="stat-value">{{ appVouchers.length }}</strong>
        <span class="stat-sub">{{ latestVoucher ? `${latestVoucher['凭单编号']} · ${latestVoucher.status}` : '尚无凭单' }}</span>
      </article>
      <article class="stat-card" data-testid="todo-card-summary">
        <span class="stat-label">补样待办（{{ selectedApp?.['申请编号'] }}）</span>
        <strong class="stat-value">{{ openTodos.length }}</strong>
        <span class="stat-sub">开放中 / 共 {{ appTodos.length }} 条</span>
      </article>
    </div>

    <p v-if="notice" class="notice" data-testid="scenario-notice">{{ notice }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="scenario-error">操作失败：{{ errorMessage }}</p>

    <div class="scenario-grid">
      <!-- 左：操作编排 -->
      <div class="panel">
        <h3>剧本操作</h3>
        <label class="field-line">
          <span>选择重训申请</span>
          <select v-model.number="selectedAppId" data-testid="app-select" @change="reload">
            <option v-for="app in state?.applications ?? []" :key="app.id" :value="app.id">
              {{ app['申请编号'] ?? app['登记编号'] }}｜{{ app['目标类别'] }}｜{{ app.status }}
            </option>
          </select>
        </label>

        <div class="step-list">
          <button class="btn step-btn" data-testid="step-confirm" type="button" :disabled="busy" @click="stepConfirm">
            ① 负责人确认一次重训
          </button>
          <button class="btn step-btn" data-testid="step-claim" type="button" :disabled="busy || !activeRound" @click="stepClaim">
            ② 独立执行器领取候选（留存合格证据）
          </button>
          <button class="btn step-btn danger" data-testid="step-revoke" type="button" :disabled="busy || !revokeAnnotationId" @click="stepRevoke">
            ③ 撤销唯一合格标注{{ revokeAnnotationCode ? `（${revokeAnnotationCode}）` : '' }}
          </button>
          <button class="btn step-btn" data-testid="step-receipt-send" type="button" :disabled="busy || !activeRound" @click="stepSendReceipt">
            ④ 发送取样回执（首次按场景失败）
          </button>
          <button class="btn step-btn" data-testid="step-receipt-resend" type="button" :disabled="busy || !activeRound" @click="stepResendReceipt">
            ⑤ 回执发送失败后补交
          </button>
          <button class="btn step-btn" data-testid="step-sign" type="button" :disabled="busy || !activeRound" @click="stepSign">
            ⑥ 延迟的确切取样签收裁决
          </button>
          <label class="field-line inline">
            <span>登记版本号</span>
            <input v-model="registerVersion" data-testid="register-version" />
          </label>
          <button class="btn step-btn warn" data-testid="step-register" type="button" :disabled="busy || !activeRound" @click="stepRegister">
            ⑦ 模型版本页登记本轮输出（消费拒绝凭单闸门）
          </button>
          <button class="btn step-btn" data-testid="step-todo" type="button" :disabled="busy || !selectedApp" @click="stepTodo">
            ⑧ 对明确已空的原申请创建补样待办
          </button>
          <button class="btn step-btn" data-testid="step-restore" type="button" :disabled="busy" @click="stepRestoreAnnotation">
            ⑨ 给原申请补回一条合格标注（ANNO-BILL-A2）
          </button>
          <button class="btn step-btn" data-testid="step-recover" type="button" :disabled="busy || !selectedApp" @click="stepRecover">
            ⑩ 补样后恢复重训（生成恢复轮次）
          </button>
          <button class="btn step-btn primary" data-testid="step-register-r2" type="button" :disabled="busy || !recoverRound" @click="stepRegisterRecovered">
            ⑪ 为恢复轮次登记可用新模型
          </button>
        </div>

        <div class="tag-box">
          <h4>给另一个申请 APP-B 添标签（不得误关 A 的待办）</h4>
          <div class="tag-row">
            <input v-model="tagText" data-testid="tag-b-input" placeholder="建议标签，如：物流异常-二次核实" />
            <button class="btn" data-testid="tag-b-submit" type="button" :disabled="busy" @click="stepAddTag">添加标签到 APP-B</button>
          </div>
        </div>
      </div>

      <!-- 右：证据与查询 -->
      <div class="panel">
        <h3>预测入口真实推理（现用旧模型）</h3>
        <textarea v-model="inferText" class="infer-text" data-testid="infer-text" rows="3"></textarea>
        <div class="tag-row">
          <button class="btn primary" data-testid="infer-submit" type="button" :disabled="busy" @click="stepInfer">发送推理请求</button>
          <span v-if="inferResult" class="infer-head" data-testid="infer-result-head">
            {{ inferResult.model_version }} → <strong>{{ inferResult.category }}</strong>
            （置信度 {{ inferResult.confidence }}）
          </span>
        </div>
        <div v-if="inferResult" class="infer-result" data-testid="infer-result">
          <p class="attribution">{{ inferResult.attribution }}</p>
          <p class="receipt-line">原回执编号：{{ inferReceiptCode }}（预测记录 id={{ inferReceiptId }}）</p>
          <ul class="basis-list">
            <li v-for="(b, i) in inferResult.basis ?? []" :key="i">
              <span class="basis-type">{{ b['类型'] }}</span>{{ b['依据说明'] || b['摘要'] || JSON.stringify(b) }}
            </li>
          </ul>
        </div>

        <h3>重训详情与拒绝凭单</h3>
        <p class="detail-text" data-testid="app-detail-text">{{ detail?.detail_text }}</p>
        <div v-for="v in appVouchers" :key="v['凭单编号']" class="voucher-card" data-testid="voucher-card">
          <div class="voucher-head">
            <strong data-testid="voucher-no">{{ v['凭单编号'] }}</strong>
            <span class="badge" :class="`badge-${v.status}`">{{ v.status }}</span>
            <span class="badge bad">{{ v['拒绝类型'] }}</span>
          </div>
          <p class="voucher-reason" data-testid="voucher-reason">{{ v['拒绝原因'] }}</p>
          <dl class="voucher-grid">
            <dt>哪次撤销耗尽样本</dt>
            <dd>
              {{ v['耗尽撤销']?.['标注编号'] ?? '—' }}
              （审计 {{ v['耗尽撤销']?.['审计编号'] ?? '—' }}，
              {{ v['耗尽撤销']?.['撤销时间'] ?? '—' }}，操作人 {{ v['耗尽撤销']?.['操作人员'] ?? '—' }}）
            </dd>
            <dt>当前分类模型能否服务</dt>
            <dd>{{ v['在线模型']?.['版本号'] }} / {{ v['在线模型']?.['登记编号'] }}：
              {{ v['在线模型']?.['可服务'] ? '可服务（旧模型保持在线）' : '不可服务' }}</dd>
            <dt>何时能再办</dt>
            <dd>{{ v['可再办时间']?.['最早受理时间'] }}；条件：{{ v['可再办时间']?.['再办条件'] }}</dd>
            <dt>模型登记消费记录</dt>
            <dd>{{ (v['登记消费记录'] ?? []).length }} 次消费尝试</dd>
          </dl>
        </div>
        <p v-if="!appVouchers.length" class="muted">当前申请尚无拒绝凭单。</p>

        <h3>补样待办</h3>
        <table class="mini-table" data-testid="todo-table">
          <thead><tr><th>编号</th><th>关联申请</th><th>事项</th><th>状态</th><th>来源凭单</th></tr></thead>
          <tbody>
            <tr v-for="t in appTodos" :key="t.id" :data-testid="`todo-row-${t['待办编号']}`">
              <td>{{ t['待办编号'] }}</td>
              <td>{{ t['关联申请'] }}</td>
              <td>{{ t['事项'] }}</td>
              <td><span class="badge" :class="`badge-${t.status}`">{{ t.status }}</span></td>
              <td>{{ t['来源凭单'] || '—' }}</td>
            </tr>
            <tr v-if="!appTodos.length"><td colspan="5" class="muted">暂无补样待办</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 轮次证据时间线 -->
    <section class="panel rounds-panel" data-testid="rounds-panel">
      <h3>取样轮次证据链（候选 / 撤销 / 回执 / 签收 / 材料）</h3>
      <div v-for="r in appRounds" :key="r.id" class="round-card" :data-testid="`round-card-${r['轮次编号']}`">
        <div class="round-head">
          <strong>{{ r['轮次编号'] }}</strong>
          <span class="badge" :class="roundBadgeClass(r.status)">{{ r.status }}</span>
          <span class="muted">执行器：{{ r['独立执行器'] || '—' }} ｜ 回执：{{ r['回执状态'] }} ｜ 签收：{{ r['签收时间'] || '未签收' }}</span>
          <span v-if="r['voucher_no']" class="badge bad">凭单 {{ r['voucher_no'] }}</span>
          <span v-if="r['model_code']" class="badge ok">模型 {{ r['model_code'] }}</span>
        </div>
        <div class="round-cols">
          <div>
            <h5>候选快照（读取时刻合格证明）</h5>
            <ul>
              <li v-for="c in r.candidates ?? []" :key="`c-${c.annotation_id}`">
                {{ c['标注编号'] }}｜{{ c['标注类别'] }}｜读取时{{ c['资格结论'] }}（{{ c['读取时状态'] }}）
                ｜当前 {{ c['当前状态'] }}｜哈希 {{ c['证明哈希'] }}
              </li>
              <li v-if="!(r.candidates ?? []).length" class="muted">尚无候选</li>
            </ul>
          </div>
          <div>
            <h5>撤销链路</h5>
            <ul>
              <li v-for="x in r.revocations ?? []" :key="`rv-${x['审计编号']}`">
                {{ x['标注编号'] }} 于 {{ x['撤销时间'] }} 被 {{ x['操作人员'] }} 撤销
                （审计 {{ x['审计编号'] }}）｜导致耗尽：{{ x['导致耗尽'] ? '是' : '否' }}
                ｜撤销后合格数 {{ x['撤销后申请合格数'] }}
              </li>
              <li v-if="!(r.revocations ?? []).length" class="muted">无撤销</li>
            </ul>
          </div>
          <div>
            <h5>取样回执</h5>
            <ul>
              <li v-for="(s, i) in r.receipt?.['发送记录'] ?? []" :key="`rc-${i}`">
                第{{ s.attempt }}次 {{ s['结果'] }}（{{ s['时间'] }}）{{ s['错误'] || '' }}
              </li>
              <li v-if="!r.receipt" class="muted">回执未发送</li>
            </ul>
          </div>
          <div>
            <h5>签收实际材料</h5>
            <ul>
              <li v-for="m in r.materials ?? []" :key="`m-${m.annotation_id}-${m['读取阶段']}`">
                {{ m['标注编号'] }}｜{{ m['标注类别'] }}｜{{ m['读取阶段'] }}｜合格={{ m['当前合格'] ?? m['读取时合格'] }}
              </li>
              <li v-if="!(r.materials ?? []).length" class="muted">实际材料为空（空集不得成模）</li>
            </ul>
          </div>
        </div>
        <details class="event-details">
          <summary>事件流（{{ (r.events ?? []).length }}）</summary>
          <ul class="event-list">
            <li v-for="(e, i) in r.events ?? []" :key="`e-${i}`">{{ e.time }}｜{{ e.actor }}｜{{ e.action }}：{{ e.detail }}</li>
          </ul>
        </details>
      </div>
      <p v-if="!appRounds.length" class="muted">当前申请还没有取样轮次，先执行步骤①。</p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { workflowApi, type Row } from '@/api/workflow'

const DEFAULT_BILL_TEXT =
  '我这个月的账单里有一笔39元的会员自动续费，我没有开通也没有授权，还出现了重复扣费，请帮我核对这笔扣费。'

const state = ref<Row | null>(null)
const detail = ref<Row | null>(null)
const selectedAppId = ref<number>(1)
const busy = ref(false)
const notice = ref('')
const errorMessage = ref('')
const inferText = ref(DEFAULT_BILL_TEXT)
const inferResult = ref<Row | null>(null)
const inferReceiptCode = ref('')
const inferReceiptId = ref<number | string>('')
const tagText = ref('物流异常-接续台添加')
const registerVersion = ref('v2.4.0')

const onlineModel = computed<Row | null>(() => state.value?.online_model ?? null)
const applications = computed<Row[]>(() => state.value?.applications ?? [])
const selectedApp = computed<Row | null>(
  () => applications.value.find((a) => a.id === selectedAppId.value) ?? applications.value[0] ?? null,
)
const appCode = computed<string>(() => String(selectedApp.value?.['申请编号'] ?? ''))
const appRounds = computed<Row[]>(() =>
  (state.value?.rounds ?? []).filter((r: Row) => r['关联申请'] === appCode.value),
)
const activeRound = computed<Row | null>(() => appRounds.value[appRounds.value.length - 1] ?? null)
const recoverRound = computed<Row | null>(
  () => appRounds.value.find((r: Row) => String(r['轮次编号']).endsWith('R02')) ?? appRounds.value[appRounds.value.length - 1] ?? null,
)
const appVouchers = computed<Row[]>(() =>
  (state.value?.vouchers ?? []).filter((v: Row) => v['关联申请'] === appCode.value),
)
const latestVoucher = computed<Row | null>(() => appVouchers.value[appVouchers.value.length - 1] ?? null)
const appTodos = computed<Row[]>(() =>
  (state.value?.todos ?? []).filter((t: Row) => t['关联申请'] === appCode.value),
)
const openTodos = computed<Row[]>(() => appTodos.value.filter((t) => t.status === '待处理' || t.status === '处理中'))
const revokeAnnotationId = computed<number | null>(() => {
  const cand = activeRound.value?.candidates?.[0]
  return cand?.annotation_id ?? null
})
const revokeAnnotationCode = computed<string>(() => activeRound.value?.candidates?.[0]?.['标注编号'] ?? '')

function roundBadgeClass(status: string): string {
  if (status === '样本耗尽已拒绝') return 'badge-bad'
  if (status === '已登记模型') return 'badge-ok'
  if (status === '取样完成待训练') return 'badge-warn'
  return 'badge-muted'
}

async function reload() {
  errorMessage.value = ''
  try {
    const [stateRes, detailRes] = await Promise.all([
      workflowApi.state(),
      workflowApi.detail(selectedAppId.value),
    ])
    state.value = stateRes.state as Row
    detail.value = detailRes.detail as Row
    const apps = (state.value.applications ?? []) as Row[]
    if (!apps.some((a) => a.id === selectedAppId.value) && apps.length) {
      selectedAppId.value = apps[0].id as number
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '状态加载失败'
  }
}

async function runStep(label: string, fn: () => Promise<Row>): Promise<Row | null> {
  busy.value = true
  errorMessage.value = ''
  try {
    const res = await fn()
    notice.value = `${label}：${res.message ?? '已完成'}`
    await reload()
    return res
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
    return null
  } finally {
    busy.value = false
  }
}

async function stepConfirm() {
  if (!selectedApp.value) return
  await runStep('① 确认重训', () => workflowApi.confirm(selectedApp.value!.id))
}

async function stepClaim() {
  if (!activeRound.value) return
  await runStep('② 领取候选', () => workflowApi.claim(activeRound.value!.id))
}

async function stepRevoke() {
  if (revokeAnnotationId.value == null) return
  await runStep('③ 撤销标注', () =>
    workflowApi.revokeAnnotation(revokeAnnotationId.value as number),
  )
}

async function stepSendReceipt() {
  if (!activeRound.value) return
  const res = await runStep('④ 发送回执', () => workflowApi.sendReceipt(activeRound.value!.id))
  if (res && res.delivery && res.delivery.delivered === false) {
    notice.value = '④ 回执首次发送失败已登记（这是剧本要求的故障注入），请继续步骤⑤补交。'
  }
}

async function stepResendReceipt() {
  if (!activeRound.value) return
  await runStep('⑤ 补交回执', () => workflowApi.resendReceipt(activeRound.value!.id))
}

async function stepSign() {
  if (!activeRound.value) return
  await runStep('⑥ 签收裁决', () => workflowApi.sign(activeRound.value!.id))
}

async function stepRegister() {
  if (!activeRound.value) return
  const res = await runStep('⑦ 模型登记闸门', () =>
    workflowApi.registerModel({
      round_id: activeRound.value!['轮次编号'],
      version: registerVersion.value,
      actor: '模型版本登记员-顾衡',
    }),
  )
  if (res && res.ok === false) {
    notice.value = `⑦ 登记被闸门拒绝（符合预期）：${res.message}`
  }
}

async function stepTodo() {
  if (!selectedApp.value) return
  await runStep('⑧ 创建补样待办', () => workflowApi.createTodo(selectedApp.value!.id))
}

async function stepAddTag() {
  const res = await runStep('给 APP-B 添加标签', () =>
    workflowApi.addTag({
      案例编号: 'CASE-LOGI-B1',
      建议标签: tagText.value || '物流异常-接续台添加',
      关联案例: 'APP-B',
      关联申请: 'APP-B',
      负责人: '高远',
    }),
  )
  if (res && res.ok) notice.value = '标签已添加到 APP-B；APP-A 的补样待办状态保持不变。'
}

async function stepInfer() {
  busy.value = true
  errorMessage.value = ''
  try {
    const res = await workflowApi.infer(inferText.value)
    if (!res.ok) throw new Error(res.message)
    inferResult.value = res.result as Row
    inferReceiptCode.value = res.receipt?.['登记编号'] ?? ''
    inferReceiptId.value = res.receipt?.id ?? ''
    notice.value = `推理完成：旧模型 ${res.result?.model_version} 判定为「${res.result?.category}」`
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '推理失败'
  } finally {
    busy.value = false
  }
}

async function stepRestoreAnnotation() {
  const created = await runStep('⑨ 补回合格标注', async () => {
    const res = await workflowApi.createAnnotation({
      案例编号: 'CASE-BILL-A1',
      标注类别: '账单扣费',
      标注人员: '周敏',
      标注日期: '2026-12-03',
      登记编号: 'ANNO-BILL-A2',
      负责人: '周敏',
      附注: '接续台补回的合格标注，用于恢复 APP-A',
    })
    if (!res.ok) return res
    await workflowApi.action('annotation', res.entry.id as number, '确认标注', '周敏')
    return res
  })
  if (created?.ok) notice.value = '⑨ 补回标注 ANNO-BILL-A2 已登记并确认，APP-A 合格池恢复为 1 条。'
}

async function stepRecover() {
  if (!selectedApp.value) return
  await runStep('⑩ 恢复重训', () => workflowApi.recover(selectedApp.value!.id))
}

async function stepRegisterRecovered() {
  if (!recoverRound.value) return
  const res = await runStep('⑪ 恢复轮次登记新模型', () =>
    workflowApi.registerModel({
      round_id: recoverRound.value!['轮次编号'],
      version: 'v2.4.0',
      actor: '沈砚',
    }),
  )
  if (res && res.ok === true) {
    notice.value = `⑪ 新模型 ${res.model?.['版本号']}（${res.model?.['登记编号']}）已放行登记；在线旧模型保持服务。`
  }
}

async function runScript() {
  // 一键剧本：每一步都基于最新后端状态，幂等接口会返回已有结果。
  await stepConfirm()
  await reload()
  await stepClaim()
  await stepRevoke()
  await stepSendReceipt()
  await stepResendReceipt()
  await stepSign()
  await stepRegister()
  await stepTodo()
  await stepAddTag()
  await stepInfer()
  await stepRestoreAnnotation()
  await stepRecover()
  await stepRegisterRecovered()
  await reload()
  notice.value = '剧本演练完成：请查看拒绝凭单、补样待办、推理回执与恢复轮次新模型。'
}

onMounted(reload)
</script>

<style scoped>
.scenario-grid { display: grid; grid-template-columns: minmax(360px, 460px) 1fr; gap: 14px; align-items: start; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.panel h3 { margin: 0 0 10px; font-size: 15px; }
.panel h4 { margin: 12px 0 6px; font-size: 13px; }
.stat-sub { display: block; color: var(--muted); font-size: 12px; margin-top: 4px; line-height: 1.5; }
.notice { background: #eef6ec; border: 1px solid #bcd9b4; color: #23501b; border-radius: 8px; padding: 8px 12px; font-size: 13px; }
.field-line { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); margin-bottom: 10px; }
.field-line.inline { flex-direction: row; align-items: center; gap: 8px; }
.field-line select, .field-line input { padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.step-list { display: flex; flex-direction: column; gap: 8px; }
.step-btn { text-align: left; font-size: 13px; padding: 9px 12px; }
.step-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.step-btn.danger { border-color: #f0b8b0; color: #b42318; }
.step-btn.warn { border-color: #e7d29a; color: #8a6110; }
.step-btn.primary { background: var(--brand); border-color: var(--brand); color: #fff; }
.tag-box { margin-top: 14px; border-top: 1px dashed var(--border); padding-top: 8px; }
.tag-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.tag-row input, .infer-text { flex: 1; min-width: 200px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; font-family: inherit; }
.infer-text { width: 100%; resize: vertical; margin-bottom: 8px; }
.infer-head { font-size: 13px; color: #163e32; }
.infer-result { margin-top: 10px; background: #f6f9f5; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
.attribution { font-size: 13px; line-height: 1.7; margin: 0 0 6px; }
.receipt-line { font-size: 12px; color: var(--muted); margin: 0 0 8px; }
.basis-list { margin: 0; padding-left: 18px; font-size: 12px; line-height: 1.7; }
.basis-type { display: inline-block; background: #dce9cc; color: #163e32; border-radius: 4px; padding: 0 6px; margin-right: 6px; font-size: 11px; }
.detail-text { font-size: 13px; line-height: 1.7; background: #f6f9f5; border-radius: 8px; padding: 8px 12px; }
.voucher-card { border: 1px solid #e7c9c4; background: #fdf7f6; border-radius: 8px; padding: 10px 12px; margin: 10px 0; }
.voucher-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.voucher-reason { font-size: 12px; line-height: 1.7; margin: 8px 0; color: #4a2c27; }
.voucher-grid { display: grid; grid-template-columns: 150px 1fr; gap: 4px 10px; margin: 0; font-size: 12px; }
.voucher-grid dt { color: var(--muted); }
.voucher-grid dd { margin: 0; line-height: 1.6; }
.badge { display: inline-block; border-radius: 999px; padding: 1px 9px; font-size: 11px; background: #e5e7eb; color: #374151; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-bad, .badge.bad { background: #fee2e2; color: #991b1b; }
.badge-warn { background: #fef3c7; color: #92400e; }
.badge-muted { background: #e5e7eb; color: #4b5563; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-table th, .mini-table td { border: 1px solid var(--border); padding: 6px 8px; text-align: left; }
.muted { color: var(--muted); font-size: 12px; }
.rounds-panel { margin-top: 0; }
.round-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; background: #fcfdfc; }
.round-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; margin-bottom: 8px; }
.round-cols { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.round-cols h5 { margin: 0 0 4px; font-size: 12px; color: var(--muted); }
.round-cols ul, .event-list { margin: 0; padding-left: 16px; font-size: 12px; line-height: 1.6; }
.event-details { margin-top: 8px; font-size: 12px; }
.event-list { max-height: 160px; overflow: auto; margin-top: 6px; }
@media (max-width: 1100px) {
  .scenario-grid { grid-template-columns: 1fr; }
  .round-cols { grid-template-columns: 1fr 1fr; }
}
</style>

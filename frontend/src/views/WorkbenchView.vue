<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <section
      v-if="moduleKey === 'prediction'"
      class="infer-panel"
      data-testid="prediction-infer-panel"
    >
      <h3>真实推理入口 · 当前在线模型归因</h3>
      <p class="infer-hint">
        从预测入口发送一条有明确分类的描述，后端用当前在线模型推理，返回模型版本、真实类别、
        置信度与可核对依据，并落一条预测回执（空集处置与恢复期间旧模型持续服务）。
      </p>
      <div class="infer-form">
        <textarea
          v-model="inferText"
          class="infer-textarea"
          data-testid="prediction-infer-text"
          rows="3"
          placeholder="例如：我这个月的账单里有一笔未授权的会员自动续费，还出现了重复扣费，请核对这笔扣费。"
        ></textarea>
        <button
          class="btn primary"
          data-testid="prediction-infer-submit"
          type="button"
          :disabled="inferLoading"
          @click="runInference"
        >
          {{ inferLoading ? '推理中…' : '发送真实推理' }}
        </button>
      </div>
      <p v-if="inferError" class="error-text" data-testid="prediction-infer-error">{{ inferError }}</p>
      <div v-if="inferResult" class="infer-output" data-testid="prediction-infer-result">
        <p class="infer-headline">
          模型版本：<strong data-testid="prediction-infer-version">{{ inferResult.model_version }}</strong>
          ｜真实类别：<strong data-testid="prediction-infer-category">{{ inferResult.category }}</strong>
          ｜置信度：{{ inferResult.confidence }}
        </p>
        <p class="infer-attribution">{{ inferResult.attribution }}</p>
        <p class="infer-receipt">
          原回执：{{ inferReceiptCode }}（预测记录 id={{ inferReceiptId }}），
          可在下方列表核对「模型版本 / 预测类别」。
        </p>
        <ul class="infer-basis">
          <li v-for="(basisItem, index) in inferResult.basis ?? []" :key="index">
            <span class="basis-tag">{{ basisItem['类型'] }}</span>
            {{ basisItem['依据说明'] || basisItem['摘要'] || JSON.stringify(basisItem) }}
          </li>
        </ul>
      </div>
    </section>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { workflowApi, type Row } from '@/api/workflow'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const inferText = ref(
  '我这个月的账单里有一笔39元的会员自动续费，我没有开通也没有授权，还出现了重复扣费，请核对这笔扣费。',
)
const inferLoading = ref(false)
const inferError = ref('')
const inferResult = ref<Row | null>(null)
const inferReceiptCode = ref('')
const inferReceiptId = ref<number | string>('')

async function runInference() {
  inferLoading.value = true
  inferError.value = ''
  try {
    const result = await workflowApi.infer(inferText.value)
    if (!result.ok) throw new Error(result.message || '推理失败')
    inferResult.value = result.result as Row
    inferReceiptCode.value = result.receipt?.['登记编号'] ?? ''
    inferReceiptId.value = result.receipt?.id ?? ''
    await reload()
  } catch (error) {
    inferError.value = error instanceof Error ? error.message : '推理请求失败'
  } finally {
    inferLoading.value = false
  }
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.infer-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin: 12px 0;
}
.infer-panel h3 { margin: 0 0 4px; font-size: 15px; }
.infer-hint { color: var(--muted); font-size: 12px; line-height: 1.6; margin: 0 0 10px; }
.infer-form { display: flex; gap: 10px; align-items: stretch; }
.infer-textarea {
  flex: 1;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 13px;
  font-family: inherit;
  resize: vertical;
}
.infer-output {
  margin-top: 10px;
  background: #f6f9f5;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
}
.infer-headline { margin: 0 0 6px; }
.infer-attribution { line-height: 1.7; margin: 0 0 6px; }
.infer-receipt { color: var(--muted); font-size: 12px; margin: 0 0 8px; }
.infer-basis { margin: 0; padding-left: 18px; line-height: 1.7; font-size: 12px; }
.basis-tag {
  display: inline-block;
  background: #dce9cc;
  color: #163e32;
  border-radius: 4px;
  padding: 0 6px;
  margin-right: 6px;
  font-size: 11px;
}
</style>

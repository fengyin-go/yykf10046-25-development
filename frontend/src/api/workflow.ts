/** 重训空集接续台专用接口封装：全部走统一 request，业务失败以 ok=false 回显。 */
import { request } from './client'

export type Row = Record<string, any>

async function send(path: string, body: unknown = {}): Promise<Row> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
  if (!response.ok) {
    throw new Error(`接口返回 ${response.status}，操作未完成`)
  }
  return (await response.json()) as Row
}

async function read(path: string): Promise<Row> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}，数据读取失败`)
  return (await response.json()) as Row
}

export const workflowApi = {
  state: () => read('/api/workflow/state'),
  detail: (ref: string | number) => read(`/api/retrain/${encodeURIComponent(String(ref))}/detail`),
  currentModel: () => read('/api/model/current'),
  infer: (text: string, extra: Record<string, unknown> = {}) =>
    send('/api/prediction/infer', { text, actor: '接续台推理', ...extra }),
  confirm: (ref: string | number, actor = '林岚') =>
    send(`/api/retrain/${encodeURIComponent(String(ref))}/confirm`, { actor }),
  createTodo: (ref: string | number, actor = '林岚', title?: string) =>
    send(`/api/retrain/${encodeURIComponent(String(ref))}/todo`, { actor, title }),
  recover: (ref: string | number, actor = '林岚') =>
    send(`/api/retrain/${encodeURIComponent(String(ref))}/recover`, { actor }),
  claim: (roundRef: string | number, actor = '独立执行器-秦力') =>
    send(`/api/sampling/${encodeURIComponent(String(roundRef))}/claim`, { actor }),
  sendReceipt: (roundRef: string | number, actor = '取样员-何湛') =>
    send(`/api/sampling/${encodeURIComponent(String(roundRef))}/receipt/send`, { actor }),
  resendReceipt: (roundRef: string | number, actor = '取样员-何湛') =>
    send(`/api/sampling/${encodeURIComponent(String(roundRef))}/receipt/resend`, { actor }),
  sign: (roundRef: string | number, actor = '签收人-何湛') =>
    send(`/api/sampling/${encodeURIComponent(String(roundRef))}/sign`, { actor }),
  revokeAnnotation: (annoRef: string | number, actor = '标注负责人-周敏', remark?: string) =>
    send(`/api/annotation/${encodeURIComponent(String(annoRef))}/revoke`, { actor, remark }),
  registerModel: (payload: Record<string, unknown>) => send('/api/model/register', payload),
  addTag: (values: Record<string, string>) => send('/api/tag/add', values),
  createAnnotation: (values: Record<string, string>) =>
    send('/api/annotation', { values }),
  action: (moduleKey: string, id: number, action: string, actor?: string) =>
    send(`/api/${moduleKey}/${id}/actions`, { action, actor }),
}

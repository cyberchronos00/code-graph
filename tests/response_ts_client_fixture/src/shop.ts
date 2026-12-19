import axios from 'axios'

interface Payment {
  id: string
  status: string
  amount: number
}

const api = axios.create({ baseURL: runtimeConfig.apiBase })

export async function axiosRead() {
  const res = await api.get('/payments/1')
  return res.data.status
}

export async function axiosTyped() {
  const res = await api.get<Payment>('/payments/typed')
  return res.data.id
}

export async function fetchRead() {
  const row = await $fetch('/payments/1', { baseURL: runtimeConfig.apiBase })
  return (row as { status: string }).status
}

export async function fetchInline() {
  return (await $fetch('/payments/inline', { baseURL: runtimeConfig.apiBase })).status
}

export async function fetchDestructure() {
  const { id, status } = await $fetch<{ id: string, status: string }>('/payments/destructure', { baseURL: runtimeConfig.apiBase })
  return id + status
}

export async function fetchTyped() {
  return $fetch<Payment>('/payments/typed-fetch', { baseURL: runtimeConfig.apiBase })
}

export async function optionalRead() {
  const res = await api.get('/payments/1')
  return res.data.note ?? 'none'
}

export async function optionalChain() {
  const row = await $fetch('/payments/1', { baseURL: runtimeConfig.apiBase }) as { note?: string }
  return row?.note
}

export async function caseRead() {
  const res = await api.get('/payments/1')
  return res.data.Status
}

interface WrongPayment {
  cancelled: string
}

export async function typeRead() {
  const res = await api.get<WrongPayment>('/payments/1')
  return res.data.cancelled
}

async function helper(path: string) {
  return $fetch(path, { baseURL: runtimeConfig.apiBase })
}

export async function viaHelper() {
  const row = await helper('/payments/helper')
  return (row as { payment_id: string }).payment_id
}

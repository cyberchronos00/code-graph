export interface AxiosResponse<T = unknown> {
  data: T
  status: number
}

export interface AxiosInstance {
  get<T = unknown>(url: string, config?: unknown): Promise<AxiosResponse<T>>
  post<T = unknown>(url: string, data?: unknown, config?: unknown): Promise<AxiosResponse<T>>
}

export interface AxiosStatic extends AxiosInstance {
  create(config?: { baseURL?: string }): AxiosInstance
}

declare const axios: AxiosStatic
export default axios

declare function $fetch<T = unknown>(url: string, opts?: unknown): Promise<T>
declare const runtimeConfig: { apiBase: string }

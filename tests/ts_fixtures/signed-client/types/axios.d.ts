export interface AxiosResponse<T = unknown> { data: T; status: number }
export interface AxiosRequestConfig { headers?: Record<string, string>; params?: Record<string, unknown>; data?: unknown }
export interface AxiosInstance {
  get<T = unknown>(url: string, config?: AxiosRequestConfig): Promise<AxiosResponse<T>>
  post<T = unknown>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<AxiosResponse<T>>
}
declare const axios: AxiosInstance & { create(config?: AxiosRequestConfig): AxiosInstance }
export default axios

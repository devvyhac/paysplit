import axios, { CanceledError } from 'axios';
import type { AxiosError, AxiosInstance, InternalAxiosRequestConfig } from 'axios';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api/v1';

type SessionRequest = InternalAxiosRequestConfig & { sessionVersion?: number; _retry?: boolean };

class ApiClient {
  private client: AxiosInstance;
  private publicClient: AxiosInstance;
  private accessToken: string | null = null;
  private refreshToken: string | null = null;
  private sessionVersion = 0;
  private isRefreshing = false;
  private failedQueue: Array<{
    resolve: (token: string) => void;
    reject: (error: Error) => void;
  }> = [];

  constructor() {
    this.publicClient = axios.create({
      baseURL: API_BASE_URL,
      headers: {
        'Content-Type': 'application/json',
      },
      withCredentials: true,
    });

    this.client = axios.create(this.publicClient.defaults);
    this.setupInterceptors();
    this.loadTokensFromStorage();
  }

  private setupInterceptors(): void {
    // Request interceptor: attach access token
    this.client.interceptors.request.use(
      (config: SessionRequest) => {
        config.sessionVersion ??= this.sessionVersion;
        this.assertCurrentSession(config.sessionVersion);
        if (this.accessToken && config.headers) {
          config.headers.Authorization = `Bearer ${this.accessToken}`;
        }
        return config;
      },
      (error) => { throw error; },
      { synchronous: true }
    );

    // Response interceptor: handle 401 and token refresh
    this.client.interceptors.response.use(
      (response) => {
        const { sessionVersion } = response.config as SessionRequest;
        this.assertCurrentSession(sessionVersion);
        return response;
      },
      async (error: AxiosError) => {
        const originalRequest: SessionRequest | undefined = error.config;
        const sessionVersion = originalRequest?.sessionVersion;
        if (sessionVersion !== undefined) {
          this.assertCurrentSession(sessionVersion);
        }

        if (
          error.response?.status === 401 &&
          originalRequest &&
          sessionVersion === this.sessionVersion &&
          this.refreshToken &&
          !originalRequest._retry
        ) {
          originalRequest._retry = true;
          if (this.isRefreshing) {
            // Queue the request until refresh completes
            return new Promise((resolve, reject) => {
              this.failedQueue.push({ resolve, reject });
            })
              .then((token) => {
                this.assertCurrentSession(sessionVersion);
                if (originalRequest.headers) {
                  originalRequest.headers.Authorization = `Bearer ${token}`;
                }
                return this.client(originalRequest);
              });
          }

          this.isRefreshing = true;

          try {
            const newAccessToken = await this.refreshAccessToken(this.refreshToken, sessionVersion);
            this.assertCurrentSession(sessionVersion);
            this.processQueue(null, newAccessToken);
            if (originalRequest.headers) {
              originalRequest.headers.Authorization = `Bearer ${newAccessToken}`;
            }
            return this.client(originalRequest);
          } catch (refreshError) {
            this.assertCurrentSession(sessionVersion);
            this.processQueue(refreshError as Error, null);
            this.clearTokens();
            // Redirect to login on refresh failure
            if (typeof window !== 'undefined') {
              window.location.href = '/auth?session=expired';
            }
            return Promise.reject(refreshError);
          } finally {
            if (sessionVersion === this.sessionVersion) {
              this.isRefreshing = false;
            }
          }
        }

        return Promise.reject(error);
      }
    );
  }

  private async refreshAccessToken(refreshToken: string, sessionVersion: number): Promise<string> {
    const response = await this.publicClient.post<TokenPairResponse>(
      '/auth/refresh',
      { refresh_token: refreshToken }
    );

    this.assertCurrentSession(sessionVersion);
    this.accessToken = response.data.access_token;
    this.refreshToken = response.data.refresh_token;
    this.saveTokensToStorage();

    return this.accessToken;
  }

  private processQueue(error: Error | null, token: string | null): void {
    this.failedQueue.forEach(({ resolve, reject }) => {
      if (error) {
        reject(error);
      } else if (token) {
        resolve(token);
      }
    });
    this.failedQueue = [];
  }

  private loadTokensFromStorage(): void {
    if (typeof window !== 'undefined') {
      this.accessToken = localStorage.getItem('paysplit_access_token');
      this.refreshToken = localStorage.getItem('paysplit_refresh_token');
    }
  }

  private saveTokensToStorage(): void {
    if (typeof window !== 'undefined') {
      if (this.accessToken) {
        localStorage.setItem('paysplit_access_token', this.accessToken);
      } else {
        localStorage.removeItem('paysplit_access_token');
      }
      if (this.refreshToken) {
        localStorage.setItem('paysplit_refresh_token', this.refreshToken);
      } else {
        localStorage.removeItem('paysplit_refresh_token');
      }
    }
  }

  private assertCurrentSession(sessionVersion: number | undefined): void {
    if (sessionVersion !== this.sessionVersion) {
      throw new CanceledError('The authentication session changed.');
    }
  }

  private invalidateSession(): void {
    this.sessionVersion += 1;
    this.isRefreshing = false;
    this.processQueue(new CanceledError('The authentication session changed.'), null);
  }

  private clearTokens(): void {
    this.invalidateSession();
    this.accessToken = null;
    this.refreshToken = null;
    this.saveTokensToStorage();
  }

  public setTokens(accessToken: string, refreshToken: string): void {
    this.invalidateSession();
    this.accessToken = accessToken;
    this.refreshToken = refreshToken;
    this.saveTokensToStorage();
  }

  public clearAuth(): void {
    this.clearTokens();
  }

  public getAccessToken(): string | null {
    return this.accessToken;
  }

  public isAuthenticated(): boolean {
    return !!this.accessToken;
  }

  // Auth endpoints
  public async register(data: RegisterRequest): Promise<MessageResponse> {
    const response = await this.publicClient.post<MessageResponse>('/auth/register', data);
    return response.data;
  }

  public async verifyEmail(token: string): Promise<VerifyEmailResponse> {
    const { data } = await this.publicClient.post<VerifyEmailResponse>('/auth/verify-email', { token });
    if (data.session) {
      this.setTokens(data.session.access_token, data.session.refresh_token);
    }
    return data;
  }

  public async resendVerification(email: string): Promise<MessageResponse> {
    const response = await this.publicClient.post<MessageResponse>('/auth/resend-verification', { email });
    return response.data;
  }

  public async login(email: string, password: string): Promise<TokenPairResponse> {
    const response = await this.publicClient.post<TokenPairResponse>('/auth/login', { email, password });
    this.setTokens(response.data.access_token, response.data.refresh_token);
    return response.data;
  }

  public async logout(): Promise<void> {
    const refreshToken = this.refreshToken;
    this.clearAuth();
    if (refreshToken) {
      try {
        await this.publicClient.post('/auth/logout', { refresh_token: refreshToken });
      } catch {
        // Local sign-out still succeeds if the server is unreachable.
      }
    }
  }

  public async forgotPassword(email: string): Promise<MessageResponse> {
    const response = await this.publicClient.post<MessageResponse>('/auth/forgot-password', { email });
    return response.data;
  }

  public async resetPassword(token: string, newPassword: string): Promise<MessageResponse> {
    const response = await this.publicClient.post<MessageResponse>('/auth/reset-password', {
      token,
      new_password: newPassword,
      confirm_password: newPassword,
    });
    return response.data;
  }

  public async getMe(): Promise<UserSummaryResponse> {
    const response = await this.client.get<UserSummaryResponse>('/auth/me');
    return response.data;
  }

  // Generic request methods for other modules
  public get<T>(url: string, config?: object): Promise<T> {
    return this.client.get<T>(url, config).then((r) => r.data);
  }

  public post<T>(url: string, data?: object, config?: object): Promise<T> {
    return this.client.post<T>(url, data, config).then((r) => r.data);
  }

  public put<T>(url: string, data?: object, config?: object): Promise<T> {
    return this.client.put<T>(url, data, config).then((r) => r.data);
  }

  public patch<T>(url: string, data?: object, config?: object): Promise<T> {
    return this.client.patch<T>(url, data, config).then((r) => r.data);
  }

  public delete<T>(url: string, config?: object): Promise<T> {
    return this.client.delete<T>(url, config).then((r) => r.data);
  }
}

// Types matching backend schemas
export interface RegisterRequest {
  first_name: string;
  last_name: string;
  email: string;
  password: string;
  confirm_password: string;
}

export interface MessageResponse {
  message: string;
}

export interface TokenPairResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

interface VerifyEmailResponse extends MessageResponse {
  session?: TokenPairResponse | null;
}

export interface UserSummaryResponse {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  email_verified: boolean;
}

// Export singleton instance
export const apiClient = new ApiClient();
export default apiClient;
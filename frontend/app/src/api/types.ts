export interface ApiResponse {
  result_code: number;
  result_msg: string;
}

export interface Agreements {
  terms: boolean;
  sensitive_info: boolean;
  external_ai: boolean;
  not_diagnosis: boolean;
}

export interface SignupRequest {
  login_id: string;
  password: string;
  nickname?: string;
  agreements: Agreements;
  save_history: boolean;
}

export interface LoginRequest {
  login_id: string;
  password: string;
}

export interface TokenResponse extends ApiResponse {
  access_token: string;
  refresh_token: string;
}

export interface LoginResponse extends TokenResponse {
  role: 'USER' | 'COMPANY' | 'REVIEWER' | 'ADMIN';
  nickname: string;
}

export interface AvailabilityResponse extends ApiResponse {
  available: boolean;
}

export interface SignupResponse extends ApiResponse {
  user_id: number;
}

export interface ProfileResponse extends ApiResponse {
  login_id: string;
  nickname: string;
  save_history: boolean;
  created_at: string;
}

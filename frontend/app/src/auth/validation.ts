import type { Agreements } from '../api/types.ts';

export const emptyAgreements = (): Agreements => ({
  terms: false, sensitive_info: false, external_ai: false, not_diagnosis: false,
});

export function validLoginId(value: string) {
  return /^[A-Za-z0-9]{4,20}$/.test(value);
}

export function validPassword(value: string) {
  const kinds = Number(/[A-Za-z]/.test(value)) + Number(/[0-9]/.test(value)) + Number(/[^A-Za-z0-9]/.test(value));
  return value.length >= 8 && value.length <= 20 && /^[\x21-\x7e]+$/.test(value) && kinds >= 2;
}

export interface SignupFields {
  loginId: string;
  password: string;
  confirmation: string;
  nickname: string;
  agreements: Agreements;
}

export function validateSignup(fields: SignupFields): Partial<Record<keyof SignupFields, string>> {
  const errors: Partial<Record<keyof SignupFields, string>> = {};
  if (!validLoginId(fields.loginId)) errors.loginId = '아이디는 영문·숫자 4~20자로 입력해 주세요.';
  if (!validPassword(fields.password)) errors.password = '8~20자, 영문·숫자·특수문자 중 2종 이상을 사용해 주세요. 공백은 사용할 수 없어요.';
  if (!fields.confirmation || fields.password !== fields.confirmation) errors.confirmation = '비밀번호가 일치하지 않습니다.';
  const length = Array.from(fields.nickname).length;
  if (fields.nickname !== '' && (!fields.nickname.trim() || length < 2 || length > 12)) errors.nickname = '닉네임은 2~12자로 입력해 주세요.';
  if (!Object.values(fields.agreements).every(Boolean)) errors.agreements = '필수 동의 4개를 모두 확인해 주세요.';
  return errors;
}

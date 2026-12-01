import * as SecureStore from 'expo-secure-store';

import type { TokenStore } from './session';

const KEY = 'guardrail.user.refresh.v1';
const options: SecureStore.SecureStoreOptions = {
  keychainService: 'kr.gachon.guardrail.user',
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};

export const secureTokenStore: TokenStore = {
  get: () => SecureStore.getItemAsync(KEY, options),
  set: token => SecureStore.setItemAsync(KEY, token, options),
  remove: () => SecureStore.deleteItemAsync(KEY, options),
};

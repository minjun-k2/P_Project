// EAS runs this before dependency installation. Do not load local dotenv files.
// Never print environment values, including a malformed URL with credentials.
let valid = false;
try {
  const raw = process.env.EXPO_PUBLIC_API_BASE_URL;
  const url = new URL(raw);
  const loopback = /^(localhost|0\.0\.0\.0|127\..*|\[::1\])$/i.test(url.hostname)
    || url.hostname.endsWith('.localhost');
  valid = !!raw && raw === raw.trim() && url.protocol === 'https:' && !loopback
    && !url.username && !url.password && !url.search && !url.hash;
} catch { /* Fail closed without echoing the supplied value. */ }
const otherPublic = Object.keys(process.env)
  .some(key => key.startsWith('EXPO_PUBLIC_') && key !== 'EXPO_PUBLIC_API_BASE_URL');
if (!valid || otherPublic) {
  console.error('APK build requires a credential-free HTTPS EXPO_PUBLIC_API_BASE_URL in the EAS preview environment. Configure no other EXPO_PUBLIC_ variables.');
  process.exit(1);
}
console.log('APK public API configuration: valid (value omitted).');

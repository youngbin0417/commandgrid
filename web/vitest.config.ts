import { defineConfig } from 'vitest/config';

export default defineConfig({
  // 샌드박스에는 `localhost` DNS가 없을 수 있다. 127.0.0.1로 고정한다.
  server: { host: '127.0.0.1' },
  test: {
    include: ['tests/**/*.test.ts'],
    environment: 'node',
    reporters: 'default',
    api: false,
    pool: 'forks',
  },
});

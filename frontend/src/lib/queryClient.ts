import { QueryClient } from '@tanstack/react-query';

/**
 * The app's single QueryClient.
 *
 * It lives here rather than in App.tsx because it is module-scope state that
 * more than one module legitimately needs: App mounts the provider with it,
 * and AuthContext CLEARS it on logout.
 *
 * Why clearing matters: several query keys carry no tenant — `['regions']` is
 * read verbatim by Forecasting, Revenue Attainment and the target grids — so a
 * cache that outlives a sign-out can serve the previous org's rows to the next
 * user in the same tab.
 *
 * AuthContext imports this value directly instead of calling `useQueryClient()`
 * because that hook requires a QueryClientProvider above it, and AuthProvider is
 * rendered on its own in tests. Reaching for the hook made 30 of them fail with
 * "No QueryClient set" — a provider dependency the auth layer does not need and
 * should not acquire just to clear a cache.
 */
export const queryClient = new QueryClient();

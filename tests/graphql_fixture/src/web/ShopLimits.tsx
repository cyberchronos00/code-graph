import { useRefreshLimitsQuery } from './__generated__/limits';

export function useShopLimitsQuery() {
  return useRefreshLimitsQuery();
}

export function ShopLimitsPage() {
  const { data } = useShopLimitsQuery();
  return data;
}

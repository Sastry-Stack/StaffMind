import { useQueryClient } from '@tanstack/react-query';

export const useInvalidateEntity = (entityKey: string) => {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: [entityKey] });
};

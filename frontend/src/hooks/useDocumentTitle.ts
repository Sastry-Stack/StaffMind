import { useEffect } from 'react';

import { documentTitle } from '@/lib/brand';

export const useDocumentTitle = (pageName: string) => {
  useEffect(() => {
    const previous = document.title;
    document.title = documentTitle(pageName);
    return () => {
      document.title = previous;
    };
  }, [pageName]);
};

export default useDocumentTitle;

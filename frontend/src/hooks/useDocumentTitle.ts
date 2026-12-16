import { useEffect } from 'react';

import { documentTitle } from '@/lib/brand';

// DAY2-001/002/007 — Set the browser tab title per route so the page is no
// longer stuck on the static index.html title. Pages call this with their
// page name and we prepend the product brand once, in one place.
//
// The brand itself comes from `lib/brand` — NOT a literal here. AppLayout sets
// the title for every route that does not call this hook, so the string lived
// in two files and a rename could land in one of them. It now cannot.
//
// Usage:
//   useDocumentTitle('Dashboard');
//   // -> document.title === 'StaffMind — Dashboard'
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

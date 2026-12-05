import React, { useCallback, useEffect, useState } from 'react';
import App from './App.tsx';
import { LandingPage } from './components/LandingPage.tsx';

function isAppRoute(pathname: string): boolean {
  return pathname === '/app' || pathname.startsWith('/app/');
}

export function RootRouter() {
  const [pathname, setPathname] = useState<string>(() =>
    typeof window !== 'undefined' ? window.location.pathname : '/',
  );

  useEffect(() => {
    const onPopState = () => {
      setPathname(window.location.pathname);
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const navigate = useCallback((targetPath: '/' | '/app') => {
    if (window.location.pathname !== targetPath) {
      window.history.pushState(null, '', targetPath);
      setPathname(targetPath);
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, []);

  if (isAppRoute(pathname)) {
    return <App onReturnToLanding={() => navigate('/')} />;
  }

  return (
    <LandingPage
      onOpenApp={() => navigate('/app')}
      onReturnHome={() => navigate('/')}
    />
  );
}

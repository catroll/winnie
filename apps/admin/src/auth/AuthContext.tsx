import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import {
  ApiError,
  api,
  setForbiddenHandler,
  setUnauthorizedHandler,
} from '../api/client';
import type { User } from '../api/types';
import {
  clearSession,
  isExpired,
  readSession,
  writeSession,
  type StoredSession,
} from './storage';

interface AuthContextValue {
  user: User | null;
  /** True when the current account may use operator-only routes. */
  isAdmin: boolean;
  expiresAt: string | null;
  /** True when the identity comes from the tinyauth gate, not a Winnie token. */
  proxy: boolean;
  /** True while the stored session is being validated against the API. */
  checking: boolean;
  /** A one-off message for the login page, e.g. after a password change. */
  flash: string | null;
  login: (username: string, password: string, remember: boolean) => Promise<void>;
  logout: () => Promise<void>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

interface AuthState {
  session: StoredSession | null;
  checking: boolean;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>(() => {
    const session = readSession();
    return { session, checking: session !== null };
  });
  const [flash, setFlash] = useState<string | null>(null);

  // A 401 on any authenticated request means the session is gone. Drop it and
  // let the route guards send the user to the login page. A 403 does not mean
  // the session is invalid: re-read /me so a demotion takes effect in the UI
  // as well as in the API.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession();
      setState({ session: null, checking: false });
    });
    setForbiddenHandler(() => {
      void api
        .me()
        .then((user) => {
          setState((current) => {
            if (!current.session) return current;
            const refreshed: StoredSession = { ...current.session, user };
            writeSession(refreshed);
            return { session: refreshed, checking: false };
          });
        })
        .catch(() => {
          // Keep the current session; a failed refresh must not sign the user
          // out. The next request still gets 403 from the server.
        });
    });
    return () => {
      setUnauthorizedHandler(null);
      setForbiddenHandler(null);
    };
  }, []);

  // Resolve the identity once at startup. The tinyauth gate in front of the
  // console is the source of truth: when the gate identified the browser, the
  // token-less /me succeeds and its session wins over a stale Winnie token
  // (an expired or revoked token must not hide a working edge login). Only
  // when the gate has no identity do we fall back to the stored token.
  useEffect(() => {
    let alive = true;
    const stored = readSession();
    const candidate = stored && !isExpired(stored) ? stored : null;
    if (stored && !candidate) {
      clearSession();
    }
    setState({ session: candidate, checking: true });

    const adoptProxySession = (user: User) => {
      if (!alive) {
        return;
      }
      const session: StoredSession = {
        token: '',
        expiresAt: new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString(),
        user,
        persistent: false,
        proxy: true,
      };
      writeSession(session);
      setState({ session, checking: false });
    };

    const fallBackToToken = () => {
      if (!alive) {
        return;
      }
      if (!candidate) {
        setState({ session: null, checking: false });
        return;
      }
      api
        .me()
        .then((user) => {
          if (!alive) {
            return;
          }
          const refreshed: StoredSession = { ...candidate, user };
          writeSession(refreshed);
          setState({ session: refreshed, checking: false });
        })
        .catch((error: unknown) => {
          if (!alive) {
            return;
          }
          if (error instanceof ApiError && error.status === 401) {
            clearSession();
            setState({ session: null, checking: false });
            return;
          }
          // A network failure keeps the cached session; the token may be valid.
          setState({ session: candidate, checking: false });
        });
    };

    api.meAnonymous().then(adoptProxySession).catch(fallBackToToken);

    return () => {
      alive = false;
    };
  }, []);

  const login = useCallback(
    async (username: string, password: string, remember: boolean) => {
      const response = await api.login(username, password);
      const session: StoredSession = {
        token: response.access_token,
        expiresAt: response.expires_at,
        user: response.user,
        persistent: remember,
      };
      writeSession(session);
      setFlash(null);
      setState({ session, checking: false });
    },
    [],
  );

  const logout = useCallback(async () => {
    const wasProxy = state.session?.proxy === true;
    try {
      if (!wasProxy) {
        await api.logout();
      }
    } catch {
      // The local session is cleared even when the server cannot be reached.
    }
    clearSession();
    setFlash(null);
    setState({ session: null, checking: false });
    if (wasProxy) {
      // The Winnie logout cannot end the tinyauth session; send the browser to
      // the portal so the user can sign out there.
      window.location.assign('https://auth.eqr.hosts.d3v.cn/');
    }
  }, [state.session]);

  const changePassword = useCallback(
    async (currentPassword: string, newPassword: string) => {
      // The API revokes every session, including this one, on success.
      await api.changePassword(currentPassword, newPassword);
      clearSession();
      setFlash(
        'Password changed. Every session was signed out; sign in with your new password.',
      );
      setState({ session: null, checking: false });
    },
    [],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user: state.session?.user ?? null,
      isAdmin: state.session?.user.role === 'admin',
      expiresAt: state.session?.expiresAt ?? null,
      proxy: state.session?.proxy === true,
      checking: state.checking,
      flash,
      login,
      logout,
      changePassword,
    }),
    [state, flash, login, logout, changePassword],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return context;
}

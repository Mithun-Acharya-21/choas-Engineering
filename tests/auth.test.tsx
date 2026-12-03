import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../src/context/AuthContext';
import { LoginPage } from '../src/features/auth/LoginPage';
import { RegisterPage } from '../src/features/auth/RegisterPage';

// Helper component to inspect AuthContext state
const AuthInspector: React.FC = () => {
  const { user, token, isAuthenticated, role, logout } = useAuth();
  return (
    <div>
      <div data-testid="auth-status">{isAuthenticated ? 'authenticated' : 'unauthenticated'}</div>
      <div data-testid="user-email">{user?.email || 'none'}</div>
      <div data-testid="user-role">{role || 'none'}</div>
      <div data-testid="auth-token">{token || 'none'}</div>
      <button data-testid="logout-btn" onClick={logout}>
        Logout
      </button>
    </div>
  );
};

describe('Milestone M2: Authentication Architecture & UI Flows', () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('authenticates user successfully with valid credentials and sets session token', async () => {
    render(
      <MemoryRouter>
        <AuthProvider>
          <LoginPage />
          <AuthInspector />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('unauthenticated');
    });

    const submitBtn = screen.getByText('Authenticate Session');
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('authenticated');
      expect(screen.getByTestId('user-email')).toHaveTextContent('sre.lead@acme.com');
      expect(screen.getByTestId('user-role')).toHaveTextContent('TenantOwner');
    });

    expect(sessionStorage.getItem('chaos_session_token')).toBeTruthy();
  });

  it('rejects authentication with invalid credentials and displays error alert', async () => {
    render(
      <MemoryRouter>
        <AuthProvider>
          <LoginPage />
        </AuthProvider>
      </MemoryRouter>
    );

    const emailInput = screen.getByLabelText('Corporate Email Address');
    const passwordInput = screen.getByLabelText('Password');

    fireEvent.change(emailInput, { target: { value: 'sre.lead@acme.com' } });
    fireEvent.change(passwordInput, { target: { value: 'WrongPassword!' } });

    const submitBtn = screen.getByText('Authenticate Session');
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByText('Invalid email or password.')).toBeInTheDocument();
    });
  });

  it('restores authenticated session on mount from sessionStorage', async () => {
    sessionStorage.setItem('chaos_session_token', 'mock-jwt-token-lead');

    render(
      <MemoryRouter>
        <AuthProvider>
          <AuthInspector />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('authenticated');
      expect(screen.getByTestId('user-email')).toHaveTextContent('sre.lead@acme.com');
    });
  });

  it('clears session and tokens on logout', async () => {
    sessionStorage.setItem('chaos_session_token', 'mock-jwt-token-lead');

    render(
      <MemoryRouter>
        <AuthProvider>
          <AuthInspector />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('authenticated');
    });

    fireEvent.click(screen.getByTestId('logout-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('unauthenticated');
      expect(screen.getByTestId('user-email')).toHaveTextContent('none');
    });

    expect(sessionStorage.getItem('chaos_session_token')).toBeNull();
  });

  it('validates password length requirement (>= 10 chars per FR-001) during registration', async () => {
    render(
      <MemoryRouter>
        <AuthProvider>
          <RegisterPage />
        </AuthProvider>
      </MemoryRouter>
    );

    const fullNameInput = screen.getByLabelText('Full Name');
    const emailInput = screen.getByLabelText('Corporate Email Address');
    const tenantInput = screen.getByLabelText('Organization / Tenant Name');
    const passwordInput = screen.getByLabelText(/Password/i);

    fireEvent.change(fullNameInput, { target: { value: 'Test Engineer' } });
    fireEvent.change(emailInput, { target: { value: 'test@acme.com' } });
    fireEvent.change(tenantInput, { target: { value: 'Acme Test Corp' } });
    fireEvent.change(passwordInput, { target: { value: 'short' } }); // < 10 chars

    fireEvent.click(screen.getByText('Register Workspace & Login'));

    await waitFor(() => {
      expect(screen.getByText('Password must be at least 10 characters long.')).toBeInTheDocument();
    });
  });

  it('submits public registration without Bearer token, persists JWT, and attaches Bearer to protected requests', async () => {
    vi.stubEnv('VITE_USE_MOCK_DATA', 'false');

    const seenCalls: Array<{ url: string; headers: Record<string, string> }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers || {}) as Record<string, string>;
      seenCalls.push({ url, headers });

      if (url.endsWith('/auth/register')) {
        return new Response(
          JSON.stringify({
            user_id: 'user-1',
            email: 'new.owner@acme.io',
            full_name: 'New Owner',
            tenant_id: 'tenant-1',
            tenant_slug: 'acme-io',
            role: 'TenantOwner',
            access_token: 'live-jwt-access-123',
            refresh_token: 'live-jwt-refresh-456',
            token_type: 'bearer',
            expires_in: 900,
            created_at: '2026-12-03T00:00:00Z',
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.endsWith('/tenants')) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: 'tenant-1',
                name: 'Acme IO',
                slug: 'acme-io',
                tier: 'standard',
                role: 'TenantOwner',
                createdAt: '2026-12-03T00:00:00Z',
                updatedAt: '2026-12-03T00:00:00Z',
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.endsWith('/projects')) {
        return new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter>
        <AuthProvider>
          <RegisterPage />
          <AuthInspector />
        </AuthProvider>
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText('Full Name'), { target: { value: 'New Owner' } });
    fireEvent.change(screen.getByLabelText('Corporate Email Address'), { target: { value: 'new.owner@acme.io' } });
    fireEvent.change(screen.getByLabelText('Organization / Tenant Name'), { target: { value: 'Acme IO' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'StrongPassword123!' } });

    fireEvent.click(screen.getByText('Register Workspace & Login'));

    await waitFor(() => {
      expect(screen.getByTestId('auth-status')).toHaveTextContent('authenticated');
      expect(screen.getByTestId('user-email')).toHaveTextContent('new.owner@acme.io');
      expect(screen.getByTestId('auth-token')).toHaveTextContent('live-jwt-access-123');
    });

    expect(sessionStorage.getItem('chaos_session_token')).toBe('live-jwt-access-123');
    expect(sessionStorage.getItem('chaos_refresh_token')).toBe('live-jwt-refresh-456');

    const regCall = seenCalls.find((c) => c.url.endsWith('/auth/register'));
    expect(regCall).toBeDefined();
    expect(regCall!.headers['Authorization']).toBeUndefined();

    const tenantsCall = seenCalls.find((c) => c.url.endsWith('/tenants'));
    expect(tenantsCall).toBeDefined();
    expect(tenantsCall!.headers['Authorization']).toBe('Bearer live-jwt-access-123');

    const projectsCall = seenCalls.find((c) => c.url.endsWith('/projects'));
    expect(projectsCall).toBeDefined();
    expect(projectsCall!.headers['Authorization']).toBe('Bearer live-jwt-access-123');
    expect(projectsCall!.headers['X-Tenant-ID']).toBe('tenant-1');
  });
});

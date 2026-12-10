import { Navigate } from 'react-router-dom';
import { useAuth } from '../context/auth';

type ProtectedRouteProps = {
  children: React.ReactNode;
  role?: string;
  roles?: string[];
};

export function SessionStatus() {
  const { sessionError, retrySession, logout } = useAuth();
  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      {sessionError ? (
        <div role="alert" className="max-w-md rounded-lg border border-red-200 bg-white p-6 text-center">
          <p className="mb-4 text-sm text-gray-700">{sessionError}</p>
          <button onClick={retrySession} className="mr-4 rounded-lg bg-blue-600 px-4 py-2 text-sm text-white">Retry connection</button>
          <button onClick={logout} className="text-sm text-gray-600 underline">Sign out</button>
        </div>
      ) : (
        <div role="status" className="flex items-center gap-3 text-sm text-gray-500">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-gray-200 border-b-blue-600" />
          Connecting to your workspace...
        </div>
      )}
    </div>
  );
}

export function ProtectedRoute({ children, role, roles }: ProtectedRouteProps) {
  const { user, loading } = useAuth();
  const allowedRoles = roles ?? (role ? [role] : undefined);

  if (loading) {
    return <SessionStatus />;
  }

  if (!user) return <Navigate to="/login" replace />;
  if (allowedRoles && !allowedRoles.includes(user.role)) return <Navigate to="/" replace />;

  return <>{children}</>;
}

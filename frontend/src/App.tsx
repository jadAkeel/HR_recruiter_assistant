import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './context/AuthContext';
import { useAuth } from './context/auth';
import { Layout } from './components/Layout';
import { ProtectedRoute, SessionStatus } from './components/ProtectedRoute';
import Login from './pages/Login';
import Register from './pages/Register';
import RecruiterDashboard from './pages/recruiter/Dashboard';
import Jobs from './pages/recruiter/Jobs';
import BulkUpload from './pages/recruiter/BulkUpload';
import Candidates from './pages/recruiter/Candidates';
import Matching from './pages/recruiter/Matching';
import MatchResults from './pages/recruiter/MatchResults';
import RecruiterInterviews from './pages/recruiter/Interviews';
import Reports from './pages/recruiter/Reports';
import UploadCV from './pages/candidate/UploadCV';
import PublicInterview from './pages/PublicInterview';
import LiveInterview from './pages/LiveInterview';
import VideoInterview from './pages/VideoInterview';

function HomeRedirect() {
  const { user, loading } = useAuth();
  if (loading) {
    return <SessionStatus />;
  }
  if (!user) return <Navigate to="/login" replace />;
  return <Navigate to="/dashboard" replace />;
}

function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/" element={<HomeRedirect />} />

          <Route element={<ProtectedRoute><Layout /></ProtectedRoute>}>
            <Route path="/dashboard" element={<RecruiterDashboard />} />
            <Route path="/jobs" element={<Jobs />} />
            <Route path="/candidates" element={<Candidates />} />
            <Route path="/bulk-upload" element={<BulkUpload />} />
            <Route path="/matching" element={<Matching />} />
            <Route path="/match-results" element={<MatchResults />} />
            <Route path="/interviews" element={<RecruiterInterviews />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/upload-cv" element={<UploadCV />} />
          </Route>
          <Route path="/interview/:session_id" element={<PublicInterview />} />
          <Route path="/interview/live/:session_id" element={<LiveInterview />} />
          <Route path="/interview/video/:session_id" element={<VideoInterview />} />
          <Route path="*" element={<HomeRedirect />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;

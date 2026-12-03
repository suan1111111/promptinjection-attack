import Home from './pages/Home'
import ImageSecurity from './pages/ImageSecurity'

export default function App() {
  return window.location.pathname.replace(/\/$/, '') === '/image-security' ? <ImageSecurity /> : <Home />
}

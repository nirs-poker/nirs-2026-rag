import { useAuth } from '../Auth'

export function ProfileAvatar({ className = '' }: { className?: string }) {
  const { user } = useAuth()
  return <span className={`avatar${className ? ` ${className}` : ''}`} aria-hidden="true">{user?.name[0]}</span>
}

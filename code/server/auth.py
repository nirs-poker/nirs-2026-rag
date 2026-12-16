"""Password hashing, opaque cookie sessions, CSRF and bounded login attempts."""
import base64
import hashlib
import hmac
import os
import re
import secrets
from http.cookies import SimpleCookie
from storage import ApiError, text

COOKIE = 'poker_session'


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=67108864)
    return 'scrypt$32768$8$3$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(derived).decode()


DUMMY_HASH = password_hash('not-a-user', salt=b'0' * 16)


def password_matches(password, encoded):
    try:
        kind, n, r, p, salt, digest = encoded.split('$')
        if (kind, n, r, p) != ('scrypt', '32768', '8', '3'):
            return False
        candidate = password_hash(password, base64.b64decode(salt))
        return hmac.compare_digest(candidate, encoded)
    except (ValueError, TypeError):
        return False


def credentials(payload, register=False):
    email = text(payload.get('email'), 254).casefold()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) or not email.isascii():
        raise ApiError(400, 'Введите корректный email.')
    password = payload.get('password')
    if not isinstance(password, str) or not (8 if register else 1) <= len(password) <= 128:
        raise ApiError(400, 'Пароль должен содержать от 8 до 128 символов.')
    if register and (payload.get('confirmation') != password or payload.get('consent') is not True):
        raise ApiError(400, 'Проверьте повтор пароля и согласие с учебным назначением.')
    return email, password


def cookie_header(token='', clear=False):
    cookie = SimpleCookie()
    cookie[COOKIE] = token
    item = cookie[COOKIE]
    item['path'], item['httponly'], item['samesite'] = '/', True, 'Lax'
    item['max-age'] = 0 if clear else 604800
    if os.getenv('SESSION_COOKIE_SECURE', '1') != '0':
        item['secure'] = True
    return ('Set-Cookie', item.OutputString())


def token_from(environ):
    try:
        cookie = SimpleCookie(environ.get('HTTP_COOKIE', ''))
        token = cookie[COOKIE].value
        return token if re.fullmatch(r'[A-Za-z0-9_-]{43}', token) else ''
    except (KeyError, ValueError):
        return ''


def public_user(row):
    return {'id': str(row['id']), 'name': row['name'], 'email': row['email'], 'highlightTerms': bool(row['highlight_terms'])}


class Auth:
    def __init__(self, db):
        self.db = db

    def limit(self, email, ip):
        key = hashlib.sha256((email + '\0' + ip).encode()).digest()
        with self.db.transaction() as cur:
            cur.execute('INSERT INTO auth_attempts(bucket,attempts,expires_at) VALUES(%s,1,UTC_TIMESTAMP()+INTERVAL 15 MINUTE) ON DUPLICATE KEY UPDATE attempts=IF(expires_at<UTC_TIMESTAMP(),1,attempts+1),expires_at=IF(expires_at<UTC_TIMESTAMP(),UTC_TIMESTAMP()+INTERVAL 15 MINUTE,expires_at)', (key,))
            cur.execute('SELECT attempts FROM auth_attempts WHERE bucket=%s', (key,))
            count = cur.fetchone()['attempts']
        if count > 10:
            raise ApiError(429, 'Слишком много попыток. Повторите через 15 минут.')

    def start(self, payload, register, ip):
        import pymysql
        email, password = credentials(payload, register)
        self.limit(email, ip)
        if register:
            name = text(payload.get('name'), 80)
            hashed = password_hash(password)
            try:
                with self.db.transaction() as cur:
                    cur.execute('INSERT INTO users(name,email,password_hash) VALUES(%s,%s,%s)', (name, email, hashed))
                    user_id = cur.lastrowid
            except pymysql.err.IntegrityError as error:
                raise ApiError(409, 'Такой аккаунт уже существует.') from error
        else:
            with self.db.transaction() as cur:
                cur.execute('SELECT id,password_hash FROM users WHERE email=%s', (email,))
                row = cur.fetchone()
            # Equal expensive work for an unknown account; no reversible passwords.
            hashed = row['password_hash'] if row else DUMMY_HASH
            valid = password_matches(password, hashed)
            if not row or not valid:
                raise ApiError(401, 'Неверный email или пароль.')
            user_id = row['id']
        token, csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
        with self.db.transaction() as cur:
            cur.execute('INSERT INTO sessions(token_hash,user_id,csrf_token,expires_at) VALUES(%s,%s,%s,UTC_TIMESTAMP()+INTERVAL 7 DAY)', (hashlib.sha256(token.encode()).digest(), user_id, csrf))
            cur.execute('SELECT * FROM users WHERE id=%s', (user_id,))
            user = cur.fetchone()
            cur.execute('DELETE FROM auth_attempts WHERE bucket=%s', (hashlib.sha256((email + '\0' + ip).encode()).digest(),))
        return {'user': public_user(user), 'csrfToken': csrf}, cookie_header(token)

    def require(self, environ, mutation=False):
        token = token_from(environ)
        if not token:
            raise ApiError(401, 'Войдите в аккаунт.')
        with self.db.transaction() as cur:
            cur.execute('SELECT u.id,u.name,u.email,u.highlight_terms,s.csrf_token FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=%s AND s.expires_at>UTC_TIMESTAMP()', (hashlib.sha256(token.encode()).digest(),))
            row = cur.fetchone()
        if not row:
            raise ApiError(401, 'Сессия истекла. Войдите снова.')
        if mutation and not hmac.compare_digest(environ.get('HTTP_X_CSRF_TOKEN', '').encode(), row['csrf_token'].encode()):
            raise ApiError(403, 'Обновите страницу и повторите действие.')
        return row

    def logout(self, environ):
        with self.db.transaction() as cur:
            cur.execute('DELETE FROM sessions WHERE token_hash=%s', (hashlib.sha256(token_from(environ).encode()).digest(),))
        return {}, cookie_header(clear=True)

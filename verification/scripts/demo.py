"""Launch an isolated, disposable local server for the live demonstration."""
from pgutil import cluster, server
import secrets


def main():
    with cluster('demo-' + secrets.token_hex(4)) as root, server(root):
        print('http://127.0.0.1:8000/app/index.html')
        print('http://127.0.0.1:8000/docs')
        print('Use a new test account. Data directory:', root)
        input('Press Enter to stop FastAPI and PostgreSQL. ')


if __name__ == '__main__':
    main()

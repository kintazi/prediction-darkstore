import bcrypt

def hash_password(password: str):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

def compare_password(hashed_password: str, password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed_password.encode())
    except (ValueError, TypeError):
        return False

if __name__ == "__main__":
    print(hash_password("password"))

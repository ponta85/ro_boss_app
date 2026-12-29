from app import app
with app.test_client() as c:
    assert c.get('/').status_code == 200
    assert c.get('/api/data').status_code == 200
    assert c.get('/api/forecast').status_code == 200
print('基本HTTPテスト: OK')

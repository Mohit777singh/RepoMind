import sys
sys.path.insert(0, 'backend')
from app.database import SessionLocal
from app.models.user import User
from app.security import create_access_token
import httpx

db = SessionLocal()
user10 = db.query(User).filter(User.id == 10).first()
token = create_access_token(data={'sub': str(user10.id)})
db.close()

headers = {'Authorization': f'Bearer {token}'}

with httpx.Client(base_url='http://127.0.0.1:8000/api', headers=headers) as client:
    r_repos = client.get('/repositories')
    print('GET /repositories Status:', r_repos.status_code)
    repos = r_repos.json()
    print('Repos count:', len(repos))
    for r in repos:
        repo_id = r['id']
        print(f" - ID {repo_id}: {r['full_name']}, stored_issues: {r.get('stored_issues_count')}, open_issues: {r.get('open_issues_count')}")
        
        r_issues = client.get(f"/repositories/{repo_id}/issues")
        print('   GET /issues Status:', r_issues.status_code)
        issues = r_issues.json()
        print('   Total issues in response:', issues.get('total'), 'items:', len(issues.get('items', [])))

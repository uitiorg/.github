# uitiorg/.github

조직이 함께 쓰는 GitHub Actions 공용 워크플로와 액션, 이슈·PR 템플릿을 둔다. 다른 저장소의 CI가 어디서 무엇을 가져다 쓰는지, 어떤 러너로 가는지는 이 문서와 `tools/ci-inventory`로 확인한다.

**이 저장소는 공개 저장소다.**

- 계정 ID, 버킷 이름, 내부 호스트, 비공개 저장소 이름을 파일에 쓰지 않는다. 호출자의 입력이나 secret으로 받는다.
- 점검 도구의 결과(`tools/ci-inventory/out/`)는 비공개 저장소 이름을 담고 있으므로 커밋하지 않는다. git이 무시하도록 설정돼 있다.
- GitHub Free에서는 공개 저장소가 조직 러너를 쓸 수 없고, GitHub-hosted 러너는 조직 정책상 쓰지 않는다. 그래서 이 저장소에는 자체 CI가 없다. 변경은 호출하는 저장소에서 확인한다(아래 "공용 워크플로 바꾸는 법").

## 공용 워크플로

호출 예: `uses: uitiorg/.github/.github/workflows/review-dog.yml@main`

| 파일 | 하는 일 | 입력 (기본값) | 받는 secret | runs-on | 주의 |
|---|---|---|---|---|---|
| `review-dog.yml` | detekt로 Kotlin 정적 분석, reviewdog으로 PR에 리뷰 | `java-version` (17) | 없음 | `self-hosted` | 설정은 `config/detekt/detekt.yml` |
| `jacoco-rule.yml` | Jacoco 커버리지를 PR 코멘트로 게시 | `java-version` (17), `min-coverage-overall` (30), `min-coverage-changed` (50) | 없음 | `self-hosted` | 기준 미달이어도 실패시키지 않음 |
| `add-to-org-project.yml` | 이슈·PR을 조직 프로젝트에 추가 | `project-url` (조직 프로젝트 2번) | `ADD_TO_PROJECT_PAT` | `self-hosted, macOS, ARM64` | |
| `auto-sync-main-develop-branch.yml` | `main` 머지 뒤 `develop`으로 동기화. 충돌이면 PR을 남김 | `main_branch` (main), `develop_branch` (develop) | `GITHUB_TOKEN` | `self-hosted` | 선언한 secret 이름(`GITHUB_TOKEN`)과 본문이 읽는 이름(`GH_TOKEN`)이 다르다. 호출자 1곳은 꺼져 있다 |
| `backend-deploy.yml` | Gradle 빌드, ECR 푸시, EC2에 SSH로 배포 스크립트 실행 | `deploy-script`, `target-branch` | `REPO_NAME`, `ACCESS_KEY`, `SECRET_KEY`, `INSTANCE_IP`, `INSTANCE_USERNAME`, `INSTANCE_KEY`, `SSH_PORT` | `self-hosted, macOS, ARM64, Primary` | EKS 배포가 아니라 EC2 배포 |
| `code-review.yml` | Gemini로 PR 리뷰 코멘트 | `pr_number` | `GEMINI_API_KEY` | `self-hosted` | 호출하는 저장소 없음. 정리 후보 |

## 공용 액션

| 경로 | 하는 일 |
|---|---|
| `actions/ci-artifact` | GitHub artifact 대신 비공개 Cloudflare R2로 CI 산출물을 전달한다. 자세한 것은 그 폴더의 README |

## 러너와 라벨

조직 러너는 4대다. Mac 2대(macOS ARM64), Oracle 서버 1대(Linux ARM64), juuc 1대(Windows PC의 WSL Ubuntu, Linux X64).

잡은 기계가 아니라 성격으로 러너를 고른다.

| 라벨 | 이런 잡 | 받는 러너 |
|---|---|---|
| `trusted` | secret을 쓰거나 외부에 쓰는 잡(배포, 푸시, 업로드) | Mac 2대 |
| `heavy` | Gradle·pnpm 빌드와 테스트, Playwright, 도커 | juuc |
| `check` | secret 없는 가벼운 검사 | juuc, Oracle |
| `Juucheol`, `oracle-a1`, `semugpt-dev`, `semugpt-prod` | 그 기계에만 있는 것이 꼭 필요한 잡 | 그 기계 |

```yaml
jobs:
  test:
    runs-on: [self-hosted, heavy]
  deploy:
    runs-on: [self-hosted, trusted]
  publish:
    # pin: 이 Mac에 로그인된 wrangler를 쓴다
    runs-on: [self-hosted, Juucheol]
```

규칙:

1. `runs-on`은 `[self-hosted, <라벨>]`로 쓴다. `self-hosted`만 쓰면 아무 러너로나 간다.
2. 기계 라벨을 쓸 때는 `runs-on` 바로 위나 같은 줄에 `# pin: <이유>`를 단다.
3. secret을 쓰는 잡은 `trusted`로 보낸다. juuc에는 secret이 가는 잡을 보내지 않는다. 예외는 `GITHUB_TOKEN`과 Slack 알림 webhook이다.
4. GitHub-hosted 러너(`ubuntu-latest` 등)와 `actions/upload-artifact`, `actions/download-artifact`는 쓰지 않는다. 산출물은 `actions/ci-artifact`로 전달한다.
5. `macOS`, `ARM64`, `X64`, `Linux`, `zerro-ci-light`, `Primary`는 옮기는 중인 옛 라벨이다. 새 잡에 쓰지 않는다.
6. 배포할 컨테이너 이미지는 `--platform linux/amd64`를 명시한다. EKS 노드가 x86_64이고, Mac과 Oracle은 ARM64라서 명시하지 않으면 arm64 이미지가 나온다.

juuc가 꺼져 있으면 `heavy` 잡은 대기한다. 급하면 Mac 한 대에 `heavy`를 잠시 붙였다가 뗀다.

```bash
gh api orgs/uitiorg/actions/runners --jq '.runners[] | "\(.id) \(.name) \(.status)"'
```

```bash
gh api -X POST orgs/uitiorg/actions/runners/<러너 id>/labels --input - <<<'{"labels":["heavy"]}'
```

```bash
gh api -X DELETE orgs/uitiorg/actions/runners/<러너 id>/labels/heavy
```

## secret

- GitHub Free에서는 비공개 저장소가 조직 secret과 조직 variable을 읽지 못한다. 2026-12-13에 비공개 저장소에서 조직 secret을 읽어 보니 빈 값이었다. 그래서 secret은 저장소마다 둔다.
- 공용 워크플로는 `secrets:`에 받을 이름을 선언한다. 호출자는 자기 저장소의 secret을 그 이름에 연결한다. 저장소마다 secret 이름이 달라도 다시 넣을 필요가 없다.

```yaml
jobs:
  deploy:
    uses: uitiorg/.github/.github/workflows/<공용 워크플로>.yml@main
    secrets:
      aws-access-key-id: ${{ secrets.AWS_ECR_ACCESS_KEY_ID }}
```

## 공용 워크플로 바꾸는 법

1. 이 저장소에 브랜치를 만들어 고친다.
2. 그 워크플로를 호출하는 저장소에 시험 브랜치를 만들고 `uses: ...@<이 저장소의 브랜치>`로 바꿔 한두 번 돌린다.
3. 결과를 확인한 뒤 이 저장소의 PR을 머지한다.

호출자가 지금 `@main`을 쓰므로 머지하는 순간 모든 호출자에 반영된다. 호출자를 버전 태그(`@v1`)로 고정하는 것은 백엔드 배포 공용화 때 도입한다.

## 점검 도구: `tools/ci-inventory`

조직의 모든 워크플로를 읽어 잡이 어느 러너로 갈 수 있는지, 위 규칙을 어기는지, 실제로 어디서 돌았는지 보여 준다. GitHub API를 읽기만 한다. `gh` CLI 로그인과 PyYAML이 필요하다.

```bash
python3 tools/ci-inventory/ci_inventory.py fetch
```

```bash
python3 tools/ci-inventory/ci_inventory.py check > tools/ci-inventory/out/check.md
```

```bash
python3 tools/ci-inventory/ci_inventory.py placement --runs 4 > tools/ci-inventory/out/placement.md
```

`check`가 찾는 것:

| 항목 | 위반 여부 |
|---|---|
| GitHub-hosted 러너 사용 | 위반 |
| 어떤 러너와도 맞지 않는 `runs-on` | 위반 |
| secret을 쓰는 잡이 juuc로 갈 수 있음 | 위반 |
| 기계 라벨에 `# pin:` 이유 없음 | 위반 |
| `self-hosted`만 지정 | 참고 |
| 옛 라벨 사용 (옮길 대상) | 참고 |
| 표현식으로 된 `runs-on` | 참고 (사람이 확인) |

`check --strict`는 위반이 있으면 종료 코드 1을 낸다.

## 기타 파일

- `.github/ISSUE_TEMPLATE/`, `.github/pull_request_template.md`: 조직 기본 이슈·PR 템플릿
- `config/detekt/detekt.yml`: `review-dog.yml`이 쓰는 detekt 설정
- `AGENTS.md`: CI artifact 저장과 실행 환경 정책

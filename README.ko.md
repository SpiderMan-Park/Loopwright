# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Codex와 함께 Blender에서 캐릭터를 모델링하세요.** 캐릭터 설명문, 정면·측면·후면을 담은 삼면도, 수정할 메시 중 하나로 시작할 수 있습니다. Loopwright는 원본을 그대로 두고 실행할 때마다 결과물과 함께 렌더링 이미지, 측정값, 검토 이력을 저장합니다.

| 시작 자료 | 명령어 | 할 수 있는 작업 |
| --- | --- | --- |
| 캐릭터 아이디어 | `create` | 키, 체형, 헤어스타일, 색상을 지정해 편집 가능한 캐릭터를 만듭니다. |
| 레퍼런스 이미지 | `reference` | 정렬된 이미지에 맞춰 비율을 조정하고 각도별로 실루엣을 확인합니다. |
| 기존 모델 | `edit` | 메시를 검사하고 선택한 부분을 수정하거나 면 수 제한을 지키면서 토폴로지를 변경합니다. |

## Codex에서 시작하기

Codex에서 프로젝트 루트 폴더를 엽니다. `$loopwright`로 [프로젝트 스킬](.agents/skills/loopwright/SKILL.md)을 호출하고 무엇을 바꾸고 무엇을 유지할지 설명하세요.

> `$loopwright` 첨부한 정면도, 측면도, 후면도를 사용해 줘. 면 수를 줄이지 않고 사각형 면 10만 개를 목표로 모델링해 줘. 얼굴, 머리카락, 의상을 원본과 비교해서 차이가 가장 크게 남아 있는 부분을 보여 줘.

Codex는 작업을 기획, 레퍼런스 준비, 모델링, 테크니컬 아트, 독립 검토의 [다섯 가지 역할](.agents/skills/loopwright/references/team.md)로 나눌 수 있습니다. Blender는 로컬에서 실행됩니다. 명령줄 인터페이스(CLI)를 단독으로 실행하면 에이전트 팀을 구성하거나 클라우드 모델을 호출하지 않습니다.

## Blender와 Python 설정하기

Python 3.10 이상과 Blender가 필요합니다. 이 프로젝트는 Blender 4.2.15 LTS에서 테스트했습니다. 프로젝트 루트 폴더에서 의존성 패키지를 설치하고 실행 환경을 점검하세요.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

시스템에서 `python3` 명령어를 사용한다면 모든 예제에서 이 명령어로 Python을 실행하세요. `blender` 실행 파일이 있는 폴더를 `PATH`에 추가하거나 [.env.example](.agents/skills/loopwright/.env.example)을 같은 폴더에 `.env`라는 이름으로 복사합니다. 이 파일에 적는 경로는 파일이 있는 폴더를 기준으로 합니다. 파일은 외부에 공개하지 마세요. CLI를 간단히 실행하려면 Windows에서는 `.\loopwright.cmd`를, macOS와 Linux에서는 `sh ./loopwright`를 사용하세요.

## 세 가지 작업 방식 살펴보기

첫 번째 예제는 여행자 캐릭터를 만듭니다. 두 번째 예제에는 미리 정렬한 이미지 세 장이 필요합니다. 세 번째 예제에서는 프로젝트에 포함된 구체 모델을 사용합니다. 이때 삼각형 면 수를 2,000개까지 줄일 수 있도록 옵션을 명시합니다. Blender를 실행하기 전에 설정을 확인하려면 모델링 명령어에 `--plan`을 추가하세요.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

기본 모델은 스타일라이즈드 여행자 캐릭터로, 부위별로 나뉘어 있으며 기본 재질과 UV 매핑이 적용되어 있습니다. 고유한 신체 특징과 사실적인 얼굴 묘사, 정교한 의상 표현, 리깅에는 추가 모델링과 검토가 필요합니다.

### 메시 설정

- `--topology keep`은 입력 메시의 토폴로지를 유지합니다. 변환하려면 `triangles` 또는 `quads`를 선택하세요.
- `--faces`는 목표 면 수를 지정하고, `--face-limit`은 폴리곤 수의 상한을, `--max-triangles`는 삼각화 후의 삼각형 수 상한을 지정합니다.
- 기본적으로 메시의 면 수를 줄이지 않습니다. 면 수를 줄여도 된다면 `--reduce` 옵션과 함께 면 수 제한을 지정하세요. 면 수만 지정하면 메시 단순화가 허용되지 않습니다.
- `--prompt`에는 영어 또는 중국어로 짧은 메시 작업 지시를 입력할 수 있습니다. 명령줄 옵션을 직접 지정하면 어떤 언어를 사용하든 동일하게 작동합니다.

### 레퍼런스 이미지와 인물 모델링

비스듬한 각도에서 찍은 사진이라면 먼저 [정투영 뷰 준비 안내](.agents/skills/loopwright/references/ortho.md)를 따르세요. 캐릭터의 버전과 포즈를 확인하고 누락된 뷰를 복원한 뒤 추정으로 채운 부분을 표시합니다. `ortho`로 준비한 시트의 각 뷰를 정렬하고 결과 폴더의 내용을 검토한 뒤 폴더 경로를 `reference --ortho`에 전달하세요.

원본 사진을 측정 기준으로 유지하세요. 모델을 맞추는 데 쓸 뷰와 결과를 검증할 뷰는 구분합니다. `calibrate`와 `refine`으로 하나의 머리 모델을 여러 뷰에 맞춰 조정하세요. `retain`으로 버전 간 차이를 비교하고 `occlusion`으로 의상이 측정값에 미치는 영향을 확인할 수 있습니다. 얼굴 특징점을 자동으로 감지하려면 [선택적 의존성 패키지](requirements-face.txt)와 로컬에서 실행되는 감지기가 필요합니다. 자세한 내용은 [모델 정밀 조정 가이드](.agents/skills/loopwright/references/refinement.md)를 참고하세요.

캐릭터 설정화나 삼면도를 사용할 때는 `create` 또는 `reference`에 `--face-pins examples/face-pins.json`을 추가하고 [예시 좌표](examples/face-pins.json)를 직접 측정한 값으로 바꾸세요. 사진마다 표정이 다르면 얼굴 설정 파일의 `primary_view`에 기준이 될 `fit` 카메라 이름을 지정하세요. 눈썹, 눈, 코, 입술을 따로 평가하며 `check` 사진은 검증에만 사용합니다.

## 결과 검토하기

실행 결과 폴더에서 `result.json`을 엽니다. `output`에서 결과물을, `views`에서 렌더링한 뷰를, `evidence`에서 검토 근거를 확인합니다. `draft`는 아직 충족하지 못한 목표가 있다는 뜻입니다. `verified`는 자동 검사를 통과했다는 뜻입니다. `accepted` 상태가 되려면 검토 기록이 있어야 합니다. `failed`는 유효한 후보 모델을 얻지 못했다는 뜻입니다.

| 확인 항목 | 명령어 |
| --- | --- |
| 같은 축척으로 렌더링한 정면도, 측면도, 후면도 | `inspect-ortho MODEL.blend --portable --output runs/views` |
| 얼굴을 맞춘 뒤의 머리와 전신 뷰 | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| 연결된 각 메시 셸 내부의 자기 교차, 퇴화한 삼각형, 접힌 사각형 | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| 보정한 카메라로 원본 사진과 렌더링을 픽셀 단위로 비교 | `photo --run runs/face --panels --output runs/pixels` |
| 토폴로지가 일치하는 메시들의 표정 연동 | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[사진 검토와 표정 가이드](.agents/skills/loopwright/references/photo.md) · `--panels`로 만든 비교 이미지에는 원본 사진 일부가 포함되므로 비공개로 보관하세요. 카메라 보정 후 `photo --fit-material Head`로 재질을 조정한 사본을 저장할 수 있습니다. RGB 일치도는 해당 시점의 색상을 측정합니다. 형상과 다른 각도는 따로 확인하세요.

`--include` 뒤에는 실제 메시 이름을 입력하세요. 서로 다른 부위가 겹치는지는 눈으로 직접 확인해야 합니다. 투영 오차는 이미지 평면에서 얼마나 잘 맞는지를 나타내며, 이 값만으로는 3D 형상이 원본과 정확히 일치하는지 판단할 수 없습니다.

편집용 원본은 BLEND 파일입니다. 필요에 따라 OBJ, GLB, FBX로 내보낼 수 있습니다. GLB로 내보내면 메시가 삼각화됩니다. 모델을 사용할 애플리케이션에서 재질, 정점 가중치, 가져오기 결과를 확인하세요.

[캐릭터 모델링](.agents/skills/loopwright/references/character.md) · [CLI와 결과 검토](.agents/skills/loopwright/references/automation.md) · [예제](examples/README.md)

오프라인 테스트 전체를 실행하려면 `python -B -X utf8 tests/run_all.py` 명령어를 사용하세요.

## 라이선스

[MIT](LICENSE)

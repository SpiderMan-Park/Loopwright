# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Modelagem de personagens no Blender com o Codex.** Comece com uma descrição por escrito, uma prancha com vistas de frente, de perfil e de costas ou uma malha que você queira editar. O Loopwright mantém o original intacto e salva os resultados de cada execução com as renderizações, as medições e o histórico de revisões.

| Ponto de partida | Comando | O que você pode fazer |
| --- | --- | --- |
| Uma ideia de personagem | `create` | Defina a altura, o porte físico, o cabelo e as cores de um personagem editável. |
| Imagens de referência | `reference` | Ajuste as proporções às vistas alinhadas e confira a silhueta em cada ângulo. |
| Um modelo existente | `edit` | Inspecione a malha, ajuste partes selecionadas ou altere a topologia respeitando o limite de faces. |

## Primeiros passos no Codex

Abra a pasta raiz do projeto no Codex. Use `$loopwright` para ativar a [skill do projeto](.agents/skills/loopwright/SKILL.md) e descreva o que deve mudar e o que deve ser preservado.

> `$loopwright` Use as vistas de frente, de perfil e de costas em anexo. Tente chegar a 100.000 quadriláteros sem reduzir a malha. Compare o rosto, o cabelo e a roupa com as imagens originais e mostre as maiores diferenças que persistem.

O Codex pode dividir o trabalho entre [cinco funções](.agents/skills/loopwright/references/team.md) que abrangem planejamento, preparação das referências, modelagem, arte técnica e revisão independente. O Blender é executado localmente. Quando executada de forma independente, a interface de linha de comando (CLI) não inicia uma equipe nem faz chamadas a um modelo na nuvem.

## Configure o Blender e o Python

Use o Python 3.10 ou posterior e o Blender. O projeto foi testado com o Blender 4.2.15 LTS. Na pasta raiz do projeto, instale as dependências e verifique o ambiente.

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

Se o seu sistema usa `python3`, use esse comando em todos os exemplos. Adicione a pasta que contém o executável `blender` à variável `PATH` ou faça uma cópia de [.env.example](.agents/skills/loopwright/.env.example) com o nome `.env` na mesma pasta. Os caminhos nesse arquivo são relativos à pasta em que ele se encontra. Mantenha o arquivo privado. Os atalhos para a CLI são `.\loopwright.cmd` no Windows e `sh ./loopwright` no macOS e no Linux.

## Experimente os três fluxos de trabalho

O primeiro exemplo cria um viajante. Para o segundo, forneça três imagens alinhadas. O terceiro usa a esfera incluída no projeto e permite explicitamente reduzir a malha para 2.000 triângulos. Adicione `--plan` a um comando de modelagem para conferir as configurações antes de iniciar o Blender.

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

O modelo base incluído é um viajante estilizado com partes separadas, materiais básicos e mapeamento UV. Características anatômicas individuais, retratos realistas, roupas detalhadas e a criação do rig exigem mais trabalho de modelagem e revisão.

### Controles da malha

- `--topology keep` preserva a topologia da malha de entrada. Escolha `triangles` ou `quads` para solicitar a conversão.
- `--faces` define a quantidade desejada de faces, `--face-limit` limita o número de polígonos e `--max-triangles` limita o número de triângulos após a triangulação.
- A redução vem desativada por padrão. Para permiti-la, use `--reduce` e especifique um limite. Informar apenas a quantidade de faces não autoriza a redução.
- `--prompt` aceita instruções curtas sobre a malha em inglês ou chinês. As opções passadas diretamente na linha de comando funcionam em qualquer idioma.

### Imagens de referência e retratos

Para fotos tiradas em ângulo, siga primeiro o [guia de preparação das vistas ortográficas](.agents/skills/loopwright/references/ortho.md). Confira a versão e a pose do personagem, reconstrua as vistas que faltam e marque as áreas que precisou inferir. Use `ortho` para alinhar as vistas na prancha preparada. Depois de revisar o conteúdo da pasta, passe o caminho dela para `reference --ortho`.

Mantenha as fotos originais como referência para as medições. Separe as vistas usadas no ajuste das que serão usadas na verificação. Use `calibrate` e `refine` para ajustar um único modelo de cabeça a todas as vistas, `retain` para comparar versões e `occlusion` para verificar como a roupa afeta as medições. A detecção automática de pontos de referência faciais exige [dependências opcionais](requirements-face.txt) e um detector local. Consulte o [guia de refinamento](.agents/skills/loopwright/references/refinement.md).

Para um desenho ou uma folha com várias vistas, use `--face-pins examples/face-pins.json` com `create` ou `reference`. Substitua as [medidas de exemplo](examples/face-pins.json) pelas suas. Se as fotos mostrarem expressões diferentes, informe em `primary_view` o nome de uma câmera `fit` no arquivo de configuração do rosto. Sobrancelhas, olhos, nariz e lábios são avaliados separadamente. As fotos `check` servem apenas para verificação.

## Revise o resultado

Abra o arquivo `result.json` na pasta da execução. Confira o resultado em `output`, as vistas renderizadas em `views` e os dados que embasam a avaliação em `evidence`. O status `draft` indica que pelo menos uma meta ainda não foi atingida. O status `verified` indica que o modelo passou nas verificações automáticas. O status `accepted` exige uma revisão registrada. Uma execução com o status `failed` não gerou nenhuma versão válida.

| O que verificar | Comando |
| --- | --- |
| Vistas de frente, de perfil e de costas na mesma escala | `inspect-ortho MODEL.blend --portable --output runs/views` |
| Vistas da cabeça e do corpo após o ajuste do rosto | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| Autointerseções em cada componente conexo da malha, triângulos degenerados e quadriláteros dobrados | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| Comparar os pixels da foto original e da renderização com a câmera calibrada | `photo --run runs/face --panels --output runs/pixels` |
| Vincular uma expressão entre malhas com topologia correspondente | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[Guia de fotos e expressões](.agents/skills/loopwright/references/photo.md) · `--panels` inclui recortes das fotos originais. Mantenha-os em sigilo. Com uma vista calibrada, `photo --fit-material Head` salva uma cópia com o material ajustado. A correspondência RGB mede a cor naquela vista. Confira a geometria e os demais ângulos separadamente.

Depois de `--include`, informe os nomes reais das malhas. Verifique visualmente se há sobreposições entre as peças separadas. Os erros de projeção medem o alinhamento no plano da imagem e não permitem confirmar uma correspondência exata em 3D.

O arquivo principal editável está no formato BLEND. Você também pode exportar em OBJ, GLB e FBX. A exportação em GLB triangula a malha. Confira os materiais, os pesos dos vértices e o resultado da importação no aplicativo de destino.

[Modelagem de personagens](.agents/skills/loopwright/references/character.md) · [CLI e revisão](.agents/skills/loopwright/references/automation.md) · [Exemplos](examples/README.md)

Para executar a suíte de testes offline, use `python -B -X utf8 tests/run_all.py`.

## Licença

[MIT](LICENSE)

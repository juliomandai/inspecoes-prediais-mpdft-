import json
import pytest
from datetime import date
from django.urls import reverse
from django.contrib.auth import get_user_model

from apps.inspecoes.models import Achado, ItemChecklist, OpcaoCampo


@pytest.fixture
def cenario(db, client):
    from apps.edificacoes.models import Edificacao, Profissional
    from apps.inspecoes.models import Inspecao, InspecaoEspecialidade
    U = get_user_model()
    u = U.objects.create_user(username='ze', password='1', is_staff=True)
    client.force_login(u)
    OpcaoCampo.objects.get_or_create(campo='localizacao', label='Térreo')
    insp = Inspecao.objects.create(edificacao=Edificacao.objects.create(nome='Sede'))
    prof = Profissional.objects.create(nome='X', crea='CREA-X')
    civil = InspecaoEspecialidade.objects.create(
        inspecao=insp, especialidade='civil', data_inspecao=date.today(), conclusao='ok',
    )
    eletrica = InspecaoEspecialidade.objects.create(
        inspecao=insp, especialidade='eletrica', data_inspecao=date.today(),
    )
    civil.profissionais.set([prof])
    eletrica.profissionais.set([prof])
    itens = {i.descricao: i for i in ItemChecklist.objects.all()}
    return {'civil': civil, 'eletrica': eletrica, 'itens': itens}


def _url(esp):
    return reverse('inspecoes:achado_checklist', args=[esp.pk])


@pytest.mark.django_db
def test_itens_iniciais_vem_da_migracao(cenario):
    assert list(cenario['itens']) == [
        'Iluminação', 'Piso', 'Paredes', 'Forro', 'Instalações elétricas', 'Mobiliário', 'Portas e esquadrias',
    ]
    assert cenario['itens']['Portas e esquadrias'].grupo_tecnico == 'Esquadrias'


@pytest.mark.django_db
def test_checklist_cria_um_achado_por_item_avaliado(client, cenario):
    itens = cenario['itens']
    resp = client.post(_url(cenario['civil']), {
        'localizacao': 'Térreo', 'sub_localizacao': 'Sala 101',
        f'item_{itens["Piso"].pk}': 'nao_conforme', f'obs_{itens["Piso"].pk}': 'Trinca junto à porta',
        f'item_{itens["Forro"].pk}': 'conforme',
        f'obs_{itens["Forro"].pk}': 'ignorada em item conforme',
        f'item_{itens["Mobiliário"].pk}': 'na',
    })
    assert resp.status_code == 302

    achados = {a.verificacao: a for a in Achado.objects.filter(especialidade=cenario['civil'])}
    assert set(achados) == {'Piso', 'Forro'}

    piso = achados['Piso']
    assert piso.localizacao == 'Térreo' and piso.sub_localizacao == 'Sala 101'
    assert piso.grupo_tecnico == 'Acabamento'
    assert not piso.em_conformidade and piso.pendente_detalhamento
    assert piso.descricao_nao_conformidade == 'Trinca junto à porta'

    forro = achados['Forro']
    assert forro.em_conformidade and not forro.pendente_detalhamento
    assert forro.descricao_nao_conformidade == '' and forro.gut_total == 0


@pytest.mark.django_db
def test_checklist_sem_nenhum_item_avaliado_nao_cria_nada(client, cenario):
    resp = client.post(_url(cenario['civil']), {
        'localizacao': 'Térreo', f'item_{cenario["itens"]["Piso"].pk}': 'na',
    })
    assert resp.status_code == 200
    assert 'ao menos um item' in resp.content.decode()
    assert not Achado.objects.exists()


@pytest.mark.django_db
def test_checklist_so_existe_para_engenharia_civil(client, cenario):
    assert client.get(_url(cenario['eletrica'])).status_code == 404
    assert client.get(_url(cenario['civil'])).status_code == 200


@pytest.mark.django_db
def test_checklist_bloqueado_em_especialidade_finalizada(client, cenario):
    civil = cenario['civil']
    civil.status = 'finalizada'
    civil.save()
    client.post(_url(civil), {'localizacao': 'Térreo', f'item_{cenario["itens"]["Piso"].pk}': 'conforme'})
    assert not Achado.objects.exists()


@pytest.mark.django_db
def test_detalhe_mostra_botao_do_checklist_so_na_civil(client, cenario):
    html = client.get(reverse('inspecoes:detail', args=[cenario['civil'].inspecao_id])).content.decode()
    assert _url(cenario['civil']) in html
    assert _url(cenario['eletrica']) not in html


@pytest.mark.django_db
def test_pendente_bloqueia_finalizar_ate_ser_detalhado(client, cenario):
    civil = cenario['civil']
    itens = cenario['itens']
    client.post(_url(civil), {'localizacao': 'Térreo', f'item_{itens["Piso"].pk}': 'nao_conforme'})
    piso = Achado.objects.get(verificacao='Piso')

    client.post(reverse('inspecoes:especialidade_finalizar', args=[civil.pk]))
    civil.refresh_from_db()
    assert civil.status == 'em_andamento'

    resp = client.post(reverse('inspecoes:achado_update', args=[piso.pk]), {
        'localizacao': 'Térreo', 'sub_localizacao': '', 'verificacao': 'Piso', 'grupo_tecnico': 'Acabamento',
        'descricao_nao_conformidade': 'Piso cerâmico trincado', 'requisito_afetado': 'Durabilidade',
        'gravidade': 3, 'urgencia': 3, 'tendencia': 3, 'prioridade_risco': 2,
        'recomendacao': 'Substituir', 'direcionamento': 'manutencao', 'prazo_meses': 6,
    })
    assert resp.status_code == 302
    piso.refresh_from_db()
    assert not piso.pendente_detalhamento

    client.post(reverse('inspecoes:especialidade_finalizar', args=[civil.pk]))
    civil.refresh_from_db()
    assert civil.status == 'finalizada'


@pytest.mark.django_db
def test_pendente_fica_fora_do_acompanhamento(client, cenario):
    client.post(_url(cenario['civil']), {
        'localizacao': 'Térreo', f'item_{cenario["itens"]["Piso"].pk}': 'nao_conforme',
    })
    assert Achado.objects.get(verificacao='Piso').gut_total > 0
    assert not Achado.objects.acompanhamento().exists()


@pytest.mark.django_db
def test_sync_offline_preserva_pendente_detalhamento(client, cenario):
    payload = {
        'esp_pk': cenario['civil'].pk, 'localizacao': 'Térreo', 'sub_localizacao': 'Copa',
        'verificacao': 'Piso', 'grupo_tecnico': 'Acabamento', 'em_conformidade': False,
        'descricao_nao_conformidade': 'obs', 'pendente_detalhamento': True,
    }
    resp = client.post(reverse('inspecoes:achado_sincronizar'), data=json.dumps(payload),
                       content_type='application/json')
    assert resp.status_code == 201
    achado = Achado.objects.get(pk=resp.json()['achado_pk'])
    assert achado.pendente_detalhamento

    resp = client.patch(reverse('inspecoes:achado_sincronizar_edicao', args=[achado.pk]),
                        data=json.dumps({'gravidade': 4}), content_type='application/json')
    assert resp.status_code == 200
    achado.refresh_from_db()
    assert not achado.pendente_detalhamento


@pytest.mark.django_db
def test_sync_offline_so_de_fotos_nao_tira_pendencia(client, cenario):
    achado = Achado.objects.create(
        especialidade=cenario['civil'], localizacao='Térreo', verificacao='Piso',
        grupo_tecnico='Acabamento', pendente_detalhamento=True,
    )
    client.patch(reverse('inspecoes:achado_sincronizar_edicao', args=[achado.pk]),
                 data=json.dumps({'fotos_excluir': []}), content_type='application/json')
    achado.refresh_from_db()
    assert achado.pendente_detalhamento


@pytest.mark.django_db
def test_configuracoes_adiciona_e_remove_item(client, cenario):
    url = reverse('inspecoes:configuracoes')
    client.post(url, {'action': 'checklist_add', 'descricao': 'Louças e metais', 'grupo_tecnico': 'Instalações Hidrossanitárias'})
    novo = ItemChecklist.objects.get(descricao='Louças e metais')
    assert novo.ordem == max(i.ordem for i in cenario['itens'].values()) + 1

    client.post(url, {'action': 'checklist_add', 'descricao': 'louças e METAIS'})
    assert ItemChecklist.objects.filter(descricao__iexact='louças e metais').count() == 1

    client.post(url, {'action': 'checklist_delete', 'item_id': novo.pk})
    assert not ItemChecklist.objects.filter(pk=novo.pk).exists()

from datetime import date
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from .models import Inspecao, InspecaoEspecialidade, Achado, OpcaoCampo, VisitaTecnica
from apps.edificacoes.models import Edificacao

DOMINIO_INSTITUCIONAL = '@mpdft.mp.br'


class InspecaoForm(forms.ModelForm):
    data_criacao = forms.DateField(
        label='Data de criação da inspeção',
        input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )

    class Meta:
        model = Inspecao
        fields = ['edificacao']
        widgets = {
            'edificacao': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['edificacao'].queryset = Edificacao.objects.filter(ativo=True)
        self.fields['edificacao'].label = 'Edificação'
        # Inicializa a data de criação com a do registro (ou hoje, na criação)
        if self.instance and self.instance.pk and self.instance.criado_em:
            from django.utils import timezone
            self.fields['data_criacao'].initial = timezone.localtime(self.instance.criado_em).date()
        else:
            self.fields['data_criacao'].initial = date.today()


class EspecialidadeForm(forms.ModelForm):
    data_inspecao = forms.DateField(
        label='Data da inspeção',
        initial=date.today,
        input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )

    class Meta:
        model = InspecaoEspecialidade
        fields = ['especialidade', 'data_inspecao', 'numero_art']
        widgets = {
            'especialidade': forms.Select(attrs={'class': 'form-select'}),
            'numero_art': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ex.: 1234567890123456'}),
        }
        labels = {
            'especialidade': 'Especialidade',
            'numero_art': 'Número da ART',
        }

    def __init__(self, *args, inspecao=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.inspecao = inspecao
        # Ao criar (sem instância), oculta especialidades já cadastradas
        if inspecao and not (kwargs.get('instance') and kwargs['instance'].pk):
            existentes = list(inspecao.especialidades.values_list('especialidade', flat=True))
            self.fields['especialidade'].choices = [
                (k, v) for k, v in InspecaoEspecialidade.ESPECIALIDADE_CHOICES
                if k not in existentes
            ]
            if not self.fields['especialidade'].choices:
                self.fields['especialidade'].choices = [('', 'Todas as especialidades já foram adicionadas')]


class ConclusaoEspecialidadeForm(forms.ModelForm):
    """Formulário dedicado para a conclusão e direcionamentos de uma
    especialidade — separado de `EspecialidadeForm` (tela "Editar") porque é
    um texto redigido num momento diferente do ciclo (perto de finalizar),
    não um dado cadastral da especialidade."""

    class Meta:
        model = InspecaoEspecialidade
        fields = ['conclusao']
        widgets = {
            'conclusao': forms.Textarea(attrs={'class': 'form-control', 'rows': 6}),
        }
        labels = {
            'conclusao': 'Conclusão e direcionamentos',
        }


def choices_localizacao():
    labels = OpcaoCampo.objects.filter(campo='localizacao', ativo=True).values_list('label', flat=True)
    return [('', '— Selecione —')] + [(v, v) for v in labels]


def choices_grupo_tecnico():
    custom = OpcaoCampo.objects.filter(campo='grupo_tecnico', ativo=True).values_list('label', flat=True)
    return sorted(
        [(v, v) for _, v in Achado.GRUPO_TECNICO_CHOICES] + [(v, v) for v in custom],
        key=lambda x: x[1].lower(),
    )


class ChecklistAmbienteForm(forms.Form):
    """Ambiente informado uma única vez no checklist; a classificação de cada
    item vem de campos dinâmicos (`item_<pk>` / `obs_<pk>`) lidos em `itens_avaliados`."""
    CONFORME = 'conforme'
    NAO_CONFORME = 'nao_conforme'
    NAO_SE_APLICA = 'na'

    localizacao = forms.ChoiceField(
        label='Localização',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    sub_localizacao = forms.CharField(
        label='Sub-localização (ambiente)', max_length=200, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ex.: Sala 101, Copa, Banheiro masculino'}),
    )

    def __init__(self, *args, itens=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.itens = list(itens)
        self.fields['localizacao'].choices = choices_localizacao()

    def clean(self):
        cleaned = super().clean()
        avaliados = []
        for item in self.itens:
            situacao = self.data.get(f'item_{item.pk}', '')
            if situacao in (self.CONFORME, self.NAO_CONFORME):
                obs = self.data.get(f'obs_{item.pk}', '').strip() if situacao == self.NAO_CONFORME else ''
                avaliados.append((item, situacao, obs))
        if not avaliados:
            raise forms.ValidationError('Classifique ao menos um item como "Conforme" ou "Não conforme".')
        cleaned['itens_avaliados'] = avaliados
        return cleaned


class AchadoForm(forms.ModelForm):
    localizacao = forms.ChoiceField(
        label='Localização',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    grupo_tecnico = forms.ChoiceField(
        label='Grupo técnico',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    requisito_afetado = forms.ChoiceField(
        label='Requisito afetado',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    em_conformidade = forms.BooleanField(
        label='Item em conformidade',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'id': 'id_em_conformidade'}),
    )
    gravidade = forms.IntegerField(
        label='Gravidade (G)', min_value=1, max_value=5, required=False,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 5}),
    )
    urgencia = forms.IntegerField(
        label='Urgência (U)', min_value=1, max_value=5, required=False,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 5}),
    )
    tendencia = forms.IntegerField(
        label='Tendência (T)', min_value=1, max_value=5, required=False,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 5}),
    )
    prioridade_risco = forms.TypedChoiceField(
        label='Análise de risco (prioridade)',
        choices=[(3, 'Prioridade 3 — Mínimo'), (2, 'Prioridade 2 — Regular'), (1, 'Prioridade 1 — Crítico')],
        coerce=int, required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    direcionamento = forms.ChoiceField(
        label='Direcionamento',
        choices=Achado.DIRECIONAMENTO_CHOICES,
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    prazo_meses = forms.TypedChoiceField(
        label='Prazo para resolução',
        choices=Achado.PRAZO_CHOICES,
        coerce=int, required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = Achado
        fields = [
            'localizacao', 'sub_localizacao', 'verificacao', 'grupo_tecnico',
            'em_conformidade', 'descricao_nao_conformidade', 'requisito_afetado',
            'gravidade', 'urgencia', 'tendencia',
            'prioridade_risco', 'recomendacao', 'direcionamento', 'prazo_meses',
        ]
        widgets = {
            'sub_localizacao': forms.TextInput(attrs={'class': 'form-control'}),
            'verificacao': forms.TextInput(attrs={'class': 'form-control'}),
            'descricao_nao_conformidade': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'recomendacao': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }
        labels = {
            'sub_localizacao': 'Sub-localização',
            'verificacao': 'Item de verificação',
            'descricao_nao_conformidade': 'Descrição da não conformidade',
            'recomendacao': 'Recomendação técnica',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        loc_choices = choices_localizacao()
        instance = kwargs.get('instance')
        if instance and instance.pk and instance.localizacao:
            if (instance.localizacao, instance.localizacao) not in loc_choices:
                loc_choices.append((instance.localizacao, instance.localizacao))
        self.fields['localizacao'].choices = loc_choices

        self.fields['grupo_tecnico'].choices = [('', '— Selecione —')] + choices_grupo_tecnico()

        custom_ra = list(
            OpcaoCampo.objects.filter(campo='requisito_afetado', ativo=True)
            .values_list('label', flat=True)
        )
        ra_choices = sorted(
            [(v, v) for _, v in Achado.REQUISITO_CHOICES] + [(v, v) for v in custom_ra],
            key=lambda x: x[1].lower(),
        )
        self.fields['requisito_afetado'].choices = [('', '— Selecione —')] + ra_choices

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('em_conformidade'):
            cleaned['gravidade'] = 1
            cleaned['urgencia'] = 1
            cleaned['tendencia'] = 1
            cleaned['descricao_nao_conformidade'] = ''
            cleaned['requisito_afetado'] = ''
            cleaned['recomendacao'] = ''
            cleaned['direcionamento'] = 'manutencao'
            cleaned['prazo_meses'] = 12
            cleaned['prioridade_risco'] = 3
        else:
            # Não conforme: as notas GUT são obrigatórias (base da análise).
            for campo in ('gravidade', 'urgencia', 'tendencia'):
                if cleaned.get(campo) is None:
                    self.add_error(campo, 'Informe uma nota de 1 a 5.')
        return cleaned


class InspecaoFilterForm(forms.Form):
    edificacao = forms.ModelChoiceField(
        queryset=Edificacao.objects.filter(ativo=True),
        required=False, label='Edificação',
        empty_label='Todas as edificações',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    especialidade = forms.ChoiceField(
        choices=[('', 'Todas')] + InspecaoEspecialidade.ESPECIALIDADE_CHOICES,
        required=False, label='Especialidade',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    profissional = forms.CharField(
        required=False, label='Profissional',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Nome do profissional'}),
    )
    data_inicio = forms.DateField(
        required=False, label='Data de', input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )
    data_fim = forms.DateField(
        required=False, label='Data até', input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )
    status = forms.ChoiceField(
        choices=[('', 'Todos')] + InspecaoEspecialidade.STATUS_CHOICES,
        required=False, label='Status',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )


class VisitaTecnicaForm(forms.ModelForm):
    data_visita = forms.DateField(
        label='Data da visita',
        input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )
    disciplina = forms.ChoiceField(
        label='Disciplina',
        choices=[('', '— Selecione —')] + VisitaTecnica.DISCIPLINA_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = VisitaTecnica
        # 'participantes' é tratado na view (campos dinâmicos via request.POST.getlist)
        fields = ['data_visita', 'disciplina', 'motivo', 'achados', 'conclusoes_encaminhamentos']
        widgets = {
            'motivo': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'achados': forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'conclusoes_encaminhamentos': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }
        labels = {
            'motivo': 'Motivo da visita',
            'achados': 'Achados da visita',
            'conclusoes_encaminhamentos': 'Conclusões e encaminhamentos',
        }

    def clean_data_visita(self):
        data = self.cleaned_data['data_visita']
        if data and data > date.today():
            raise forms.ValidationError('A data da visita não pode ser futura.')
        return data


class VisitaFilterForm(forms.Form):
    data_inicio = forms.DateField(
        required=False, label='Data de', input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )
    data_fim = forms.DateField(
        required=False, label='Data até', input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )


class AcompanhamentoFilterForm(forms.Form):
    """Filtros do módulo Acompanhamento (combináveis): localidade, especialidade e status."""
    localidade = forms.ModelChoiceField(
        queryset=Edificacao.objects.filter(ativo=True),
        required=False, label='Localidade',
        empty_label='Todas as localidades',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    especialidade = forms.ChoiceField(
        choices=[('', 'Todas')] + InspecaoEspecialidade.ESPECIALIDADE_CHOICES,
        required=False, label='Especialidade',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    status = forms.ChoiceField(
        choices=[('', 'Todos')] + Achado.STATUS_ACOMPANHAMENTO_CHOICES,
        required=False, label='Status',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )


class ReclassificarForm(forms.Form):
    """Altera o encaminhamento de um achado, exigindo justificativa (rastreabilidade)."""
    para_direcionamento = forms.ChoiceField(
        label='Novo encaminhamento',
        choices=Achado.DIRECIONAMENTO_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    justificativa = forms.CharField(
        label='Justificativa da alteração',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3,
                                     'placeholder': 'Explique o motivo da reclassificação.'}),
    )

    def __init__(self, *args, atual=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._atual = atual

    def clean_para_direcionamento(self):
        novo = self.cleaned_data['para_direcionamento']
        if self._atual is not None and novo == self._atual:
            raise forms.ValidationError('Selecione um encaminhamento diferente do atual.')
        return novo


class AcompanhamentoAchadoForm(forms.ModelForm):
    """Status e dados de tratativa (campos de manutenção) editados no Acompanhamento."""
    status = forms.ChoiceField(
        label='Status', choices=Achado.STATUS_ACOMPANHAMENTO_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    os_data_abertura = forms.DateField(
        label='Data de abertura da OS', required=False, input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
    )

    class Meta:
        model = Achado
        fields = ['status', 'ordem_servico', 'os_data_abertura', 'os_observacoes']
        widgets = {
            'ordem_servico': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ex.: 12345'}),
            'os_observacoes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }
        labels = {
            'ordem_servico': 'Número da OS (Resolve)',
            'os_observacoes': 'Observações complementares',
        }


class SignUpForm(forms.Form):
    """Cadastro de novo usuário (sem permissão de administrador)."""
    nome_completo = forms.CharField(
        label='Nome completo', max_length=200,
        widget=forms.TextInput(attrs={
            'class': 'form-control', 'autofocus': True,
            'autocomplete': 'name',
        }),
    )
    email = forms.EmailField(
        label='E-mail institucional',
        widget=forms.EmailInput(attrs={
            'class': 'form-control', 'placeholder': 'nome@mpdft.mp.br…',
            'autocomplete': 'email', 'inputmode': 'email',
            'spellcheck': 'false', 'autocapitalize': 'none',
        }),
    )
    password1 = forms.CharField(
        label='Senha',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}),
    )
    password2 = forms.CharField(
        label='Confirmar senha',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'autocomplete': 'new-password'}),
    )

    def clean_nome_completo(self):
        nome = self.cleaned_data['nome_completo'].strip()
        if len(nome.split()) < 2:
            raise forms.ValidationError('Informe o nome completo (nome e sobrenome).')
        return nome

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if not email.endswith(DOMINIO_INSTITUCIONAL):
            raise forms.ValidationError('Use seu e-mail institucional (@mpdft.mp.br).')
        U = get_user_model()
        if U.objects.filter(username__iexact=email).exists() or U.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('Já existe uma conta com este e-mail.')
        return email

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('password1')
        p2 = cleaned.get('password2')
        if p1 and p2 and p1 != p2:
            self.add_error('password2', 'As senhas não coincidem.')
        if p1:
            try:
                validate_password(p1)
            except DjangoValidationError as e:
                self.add_error('password1', list(e.messages))
        return cleaned

    def save(self):
        U = get_user_model()
        email = self.cleaned_data['email']
        partes = self.cleaned_data['nome_completo'].split()
        first = partes[0]
        last = ' '.join(partes[1:])[:150] if len(partes) > 1 else ''
        user = U(
            username=email, email=email,
            first_name=first[:150], last_name=last,
            is_staff=False, is_superuser=False, is_active=True,
        )
        user.set_password(self.cleaned_data['password1'])
        user.save()
        return user

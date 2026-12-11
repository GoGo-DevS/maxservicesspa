from django import forms

from .models import DocumentoTrabajador, EstadoPago, Obra, Trabajador

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class ObraForm(forms.ModelForm):
    class Meta:
        model = Obra
        fields = ["nombre", "constructora", "activa", "inicio", "requisitos_ingreso", "notas"]
        widgets = {
            "inicio": FECHA,
            "requisitos_ingreso": forms.Textarea(attrs={"rows": 3}),
            "notas": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"inicio": "Inicio en obra", "requisitos_ingreso": "Qué pide para entrar"}


class EstadoPagoForm(forms.ModelForm):
    class Meta:
        model = EstadoPago
        fields = ["numero", "envio_desde", "envio_hasta", "pago_previsto", "estado", "nota"]
        widgets = {"envio_desde": FECHA, "envio_hasta": FECHA, "pago_previsto": FECHA}

    def __init__(self, *args, obra, **kwargs):
        self.obra = obra
        super().__init__(*args, **kwargs)
        if not self.instance.pk and not self.initial.get("numero"):
            ultimo = obra.estados_pago.order_by("-numero").values_list("numero", flat=True).first()
            self.initial["numero"] = (ultimo or 0) + 1

    def clean_numero(self):
        numero = self.cleaned_data["numero"]
        repetido = EstadoPago.objects.filter(obra=self.obra, numero=numero).exclude(pk=self.instance.pk)
        if repetido.exists():
            raise forms.ValidationError(f"La obra ya tiene un EP {numero}.")
        return numero

    def clean(self):
        datos = super().clean()
        desde, hasta = datos.get("envio_desde"), datos.get("envio_hasta")
        if desde and hasta and desde > hasta:
            self.add_error("envio_hasta", "Termina antes de empezar.")
        return datos


class TrabajadorForm(forms.ModelForm):
    """Datos del trabajador y, en el mismo formulario, cuándo vence cada documento."""

    class Meta:
        model = Trabajador
        fields = ["nombre", "rut", "cargo", "activo", "obras"]
        widgets = {"obras": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["obras"].queryset = Obra.objects.filter(activa=True)
        actuales = {}
        if self.instance.pk:
            actuales = {d.tipo: d.vence for d in self.instance.documentos.all()}
        for tipo, nombre in DocumentoTrabajador.Tipo.choices:
            self.fields[f"vence_{tipo}"] = forms.DateField(
                label=f"{nombre}: vence", required=False, widget=FECHA, initial=actuales.get(tipo),
            )

    def campos_documento(self):
        return [self[f"vence_{tipo}"] for tipo, _ in DocumentoTrabajador.Tipo.choices]

    def clean_rut(self):
        rut = self.cleaned_data["rut"].strip().upper().replace(".", "")
        if rut and Trabajador.objects.filter(rut=rut).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya hay un trabajador con ese RUT.")
        return rut

    def save(self, commit=True):
        trabajador = super().save(commit=commit)
        if commit:
            for tipo, _ in DocumentoTrabajador.Tipo.choices:
                vence = self.cleaned_data.get(f"vence_{tipo}")
                if vence:
                    DocumentoTrabajador.objects.update_or_create(
                        trabajador=trabajador, tipo=tipo, defaults={"vence": vence},
                    )
                else:
                    DocumentoTrabajador.objects.filter(trabajador=trabajador, tipo=tipo).delete()
        return trabajador

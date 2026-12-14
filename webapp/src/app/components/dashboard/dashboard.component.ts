import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { ChartConfiguration } from 'chart.js';

import { ApiService } from '../../services/api.service';
import { CompositeStateService } from '../../services/composite-state.service';
import { ComponentSummary, MetadataSummaryResponse } from '../../models/api.models';
import { CHART_COLORS } from '../../models/chart-colors';
import { ChartComponent } from '../chart/chart.component';
import { ModelViewerComponent } from '../model-viewer/model-viewer.component';

@Component({
  selector: 'app-dashboard',
  standalone: true,
  imports: [CommonModule, RouterLink, ChartComponent, ModelViewerComponent],
  templateUrl: './dashboard.component.html',
  styleUrl: './dashboard.component.scss',
})
export class DashboardComponent implements OnInit {
  summary = signal<MetadataSummaryResponse | null>(null);
  loading = signal(false);
  errorMessage = signal<string | null>(null);

  /** The pinned building currently open in the 3D viewer, if any. */
  readonly viewing = signal<{ key: string; title: string; url: string } | null>(null);
  /** `viewing()` as a 0/1-item list, so the template's `@for ... track key` builds a fresh viewer per building. */
  readonly viewers = computed(() => {
    const v = this.viewing();
    return v ? [v] : [];
  });

  byFuelChartData?: ChartConfiguration<'pie'>['data'];
  byEndUseChartData?: ChartConfiguration<'bar'>['data'];

  /** True once the composite is sized by floor area (e.g. any mix of ComStock and ResStock components) --
   * that's the only case where `ComponentSummary.unit_multiplier` (the number of representative
   * buildings/dwelling units, such as apartment count for a multifamily component) is populated and
   * worth showing as its own column. */
  readonly hasUnitMultipliers = computed(() => this.summary()?.components.some((c) => c.unit_multiplier != null) ?? false);

  readonly pieOptions: ChartConfiguration<'pie'>['options'] = {
    responsive: true,
    maintainAspectRatio: false,
  };
  readonly stackedBarOptions: ChartConfiguration<'bar'>['options'] = {
    responsive: true,
    maintainAspectRatio: false,
    scales: {
      x: { stacked: true },
      y: { stacked: true, title: { display: true, text: 'Annual energy (kWh)' } },
    },
  };

  constructor(
    private readonly api: ApiService,
    readonly compositeState: CompositeStateService,
    private readonly router: Router,
  ) {}

  ngOnInit(): void {
    if (!this.compositeState.hasComposite()) {
      this.router.navigate(['/']);
      return;
    }
    this.load();
  }

  load(): void {
    this.loading.set(true);
    this.errorMessage.set(null);
    this.api
      .getMetadataSummary({
        components: this.compositeState.components(),
        state: this.compositeState.state(),
        county_name: this.compositeState.countyName(),
        upgrade: this.compositeState.upgrade(),
      })
      .subscribe({
        next: (result) => {
          this.summary.set(result);
          this.buildCharts(result);
          this.loading.set(false);
        },
        error: (err) => {
          this.errorMessage.set(err?.error?.error ?? 'Failed to load the metadata summary.');
          this.loading.set(false);
        },
      });
  }

  private buildCharts(result: MetadataSummaryResponse): void {
    this.byFuelChartData = {
      labels: result.by_fuel.map((item) => item.key),
      datasets: [
        {
          data: result.by_fuel.map((item) => Math.round(item.annual_energy_kwh)),
          backgroundColor: CHART_COLORS,
        },
      ],
    };
    this.byEndUseChartData = {
      labels: ['Composite'],
      datasets: result.by_end_use.map((item, i) => ({
        label: item.key,
        data: [Math.round(item.annual_energy_kwh)],
        backgroundColor: CHART_COLORS[i % CHART_COLORS.length],
      })),
    };
  }

  /** URL for downloading a component's pinned building's energy model file (ComStock ".osm.gz" model or
   * ResStock ".zip" archive) -- `null` if this component has no pinned building yet (see "Select
   * Buildings"). Meant to be used directly as a link `href`, not fetched via HttpClient. */
  modelDownloadUrl(component: ComponentSummary): string | null {
    if (component.selected_bldg_id == null) {
      return null;
    }
    return this.api.getModelDownloadUrl(component.product, component.selected_bldg_id, this.compositeState.upgrade());
  }

  /** Open the 3D viewer on a component's pinned building (no-op if none is pinned yet). */
  openModelViewer(component: ComponentSummary): void {
    const bldgId = component.selected_bldg_id;
    if (bldgId == null) {
      return;
    }
    const upgrade = this.compositeState.upgrade();
    this.viewing.set({
      key: `${component.product}:${bldgId}:${upgrade}`,
      title: `${component.label ?? component.building_type} -- ${component.product} bldg_id ${bldgId}`,
      url: this.api.getModelGltfUrl(component.product, bldgId, upgrade),
    });
  }

  closeModelViewer(): void {
    this.viewing.set(null);
  }

  continueToTimeseries(): void {
    this.router.navigate(['/timeseries']);
  }
}

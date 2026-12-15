import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';

import { ApiService } from '../../services/api.service';
import { ModelViewerComponent, cameraDistance } from './model-viewer.component';

/** One-triangle glTF as a data URI, shaped like OpenStudio's output (JSON + embedded base64 buffer). */
function triangleGltfDataUri(): string {
  const positions = new Float32Array([0, 0, 0, 10, 0, 0, 0, 0, 10]);
  const bytes = new Uint8Array(positions.buffer);
  const b64 = btoa(String.fromCharCode(...bytes));
  const gltf = {
    asset: { version: '2.0' },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ mesh: 0, name: 'Surface 1' }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0 }, material: 0 }] }],
    materials: [{ name: 'Wall', pbrMetallicRoughness: { baseColorFactor: [0.8, 0.7, 0.5, 1] } }],
    buffers: [{ byteLength: bytes.length, uri: `data:application/octet-stream;base64,${b64}` }],
    bufferViews: [{ buffer: 0, byteLength: bytes.length }],
    accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: 'VEC3', min: [0, 0, 0], max: [10, 0, 10] }],
  };
  return `data:model/gltf+json;base64,${btoa(JSON.stringify(gltf))}`;
}

/** Wait (up to ~10 s) until the viewer leaves its loading state: three.js is imported lazily and the
 * glTF is loaded asynchronously, outside anything fixture.whenStable() tracks. */
async function settle(component: ModelViewerComponent): Promise<void> {
  for (let i = 0; i < 200 && component.status() === 'loading'; i++) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

describe('ModelViewerComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [ModelViewerComponent] }).compileComponents();
  });

  function create(src: string) {
    const fixture = TestBed.createComponent(ModelViewerComponent);
    fixture.componentRef.setInput('src', src);
    fixture.detectChanges();
    return fixture;
  }

  it('renders a glTF into a canvas and releases it when destroyed', async () => {
    // Validates: the OpenStudio-shaped glTF loads, a WebGL canvas is drawn, and destroy removes it.
    const fixture = create(triangleGltfDataUri());
    await settle(fixture.componentInstance);
    fixture.detectChanges();

    const host: HTMLElement = fixture.nativeElement.querySelector('[data-testid="model-viewer"]');
    expect(fixture.componentInstance.error()).toBeNull();
    expect(fixture.componentInstance.status()).toBe('ready');
    expect(host.querySelectorAll('canvas').length).toBe(1);

    fixture.destroy();
    expect(host.querySelectorAll('canvas').length).toBe(0);
  });

  it('can be driven from the keyboard', async () => {
    // Regression: the canvas wasn't focusable and had no key bindings, so keyboard-only users couldn't
    // move the view.
    const fixture = create(triangleGltfDataUri());
    await settle(fixture.componentInstance);
    const canvas: HTMLCanvasElement = fixture.nativeElement.querySelector('canvas');

    expect(canvas.tabIndex).toBe(0);
    expect(canvas.getAttribute('aria-label')).toContain('Arrow keys');
    for (const key of ['ArrowLeft', '+', '-']) {
      const event = new KeyboardEvent('keydown', { key, code: key === 'ArrowLeft' ? 'ArrowLeft' : '', cancelable: true });
      canvas.dispatchEvent(event);
      expect(event.defaultPrevented).withContext(key).toBeTrue();
    }
    fixture.destroy();
  });

  it('shows an error message when the model cannot be loaded', async () => {
    // Validates: a failed request (e.g. no published model) ends in a visible error, not an endless spinner.
    const fixture = create('/__no_such_model__.gltf');
    await settle(fixture.componentInstance);
    fixture.detectChanges();

    expect(fixture.componentInstance.status()).toBe('error');
    expect(fixture.nativeElement.textContent).toContain('Could not show the 3D model');
  });
});

describe('cameraDistance', () => {
  it('keeps the whole bounding sphere inside both fields of view', () => {
    // Regression: a fixed 3x-radius distance cut tall models off at the bottom with the 35 degree camera,
    // and fitting only the vertical field of view cropped models sideways in narrow viewers.
    for (const fov of [20, 35, 60]) {
      for (const aspect of [0.4, 1, 2.5]) {
        const d = cameraDistance(10, fov, aspect);
        const vertical = (fov * Math.PI) / 360;
        const horizontal = Math.atan(Math.tan(vertical) * aspect);
        expect(d * Math.sin(vertical)).toBeGreaterThan(10);
        expect(d * Math.sin(horizontal)).toBeGreaterThan(10);
      }
    }
  });
});

describe('ApiService.getModelGltfUrl', () => {
  it('builds the model-gltf URL with product, bldg_id and upgrade', () => {
    // Validates: the viewer asks the API for exactly the building and upgrade the dashboard row shows.
    TestBed.configureTestingModule({ providers: [provideHttpClient()] });
    const api = TestBed.inject(ApiService);

    const url = api.getModelGltfUrl('comstock', 42, '3');

    expect(url).toMatch(/\/composite\/model-gltf\?product=comstock&bldg_id=42&upgrade=3$/);
  });
});

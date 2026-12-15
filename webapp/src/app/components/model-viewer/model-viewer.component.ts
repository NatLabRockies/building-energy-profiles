import { AfterViewInit, Component, ElementRef, OnDestroy, ViewChild, input, signal } from '@angular/core';
/** How far from a bounding sphere's center a camera must sit to show the whole sphere, with a 10% margin.
 * Uses the narrower of the vertical and horizontal fields of view (the horizontal one is narrower when the
 * viewer is taller than it is wide, `aspect` = width / height < 1). */
export function cameraDistance(radius: number, verticalFovDeg: number, aspect: number): number {
  const vertical = (verticalFovDeg * Math.PI) / 360;
  const horizontal = Math.atan(Math.tan(vertical) * aspect);
  return (radius / Math.sin(Math.min(vertical, horizontal))) * 1.1;
}

/** Interactive 3D view of one building energy model, served as glTF by `GET /api/composite/model-gltf`.
 *
 * three.js is imported dynamically the first time a viewer opens, so it stays out of the main bundle.
 * The scene is rendered on demand (only when the camera moves or the panel resizes), and everything it
 * allocated is released when the component is destroyed. Create a new instance per model (e.g. via a
 * `@for ... track`) rather than changing `src` on a live one. */
@Component({
  selector: 'app-model-viewer',
  standalone: true,
  template: `
    <div class="viewer" #host data-testid="model-viewer">
      @if (status() === 'loading') {
        <p class="viewer-status">Loading 3D model&hellip; the first view of a building can take a few seconds.</p>
      }
      @if (status() === 'error') {
        <p class="viewer-status error">{{ error() }}</p>
      }
    </div>
    <p class="viewer-hint">
      Drag to orbit, scroll to zoom, right-drag to pan. Keyboard: Tab to the view, then arrow keys pan,
      Shift+arrow keys orbit, and + / &minus; zoom.
    </p>
  `,
  styles: [
    `
      .viewer {
        position: relative;
        height: 420px;
        border: 1px solid #d8dde6;
        border-radius: 6px;
        background: #f4f6fa;
        overflow: hidden;
      }
      .viewer-status {
        position: absolute;
        inset: 0;
        display: flex;
        align-items: center;
        justify-content: center;
        margin: 0;
        padding: 1rem;
        text-align: center;
      }
      .viewer canvas:focus-visible {
        outline: 2px solid #3b5bdb;
        outline-offset: -2px;
      }
      .viewer-status.error {
        color: #b3261e;
      }
      .viewer-hint {
        margin: 0.25rem 0 0;
        font-size: 0.8rem;
        color: #5f6b7a;
      }
    `,
  ],
})
export class ModelViewerComponent implements AfterViewInit, OnDestroy {
  /** URL of the glTF to show. */
  readonly src = input.required<string>();

  readonly status = signal<'loading' | 'ready' | 'error'>('loading');
  readonly error = signal<string | null>(null);

  @ViewChild('host', { static: true }) private host!: ElementRef<HTMLDivElement>;
  private disposeScene: (() => void) | null = null;
  private destroyed = false;

  async ngAfterViewInit(): Promise<void> {
    try {
      await this.show(this.src());
    } catch (err) {
      if (!this.destroyed) {
        this.error.set(`Could not show the 3D model: ${err instanceof Error ? err.message : String(err)}`);
        this.status.set('error');
      }
    }
  }

  ngOnDestroy(): void {
    this.destroyed = true;
    this.disposeScene?.();
  }

  private async show(url: string): Promise<void> {
    const [THREE, { GLTFLoader }, { OrbitControls }] = await Promise.all([
      import('three'),
      import('three/addons/loaders/GLTFLoader.js'),
      import('three/addons/controls/OrbitControls.js'),
    ]);
    const gltf = await new GLTFLoader().loadAsync(url);
    if (this.destroyed) {
      return;
    }

    const el = this.host.nativeElement;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(window.devicePixelRatio);
    renderer.setSize(el.clientWidth, el.clientHeight);
    el.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf4f6fa);
    scene.add(new THREE.HemisphereLight(0xffffff, 0x8a96a8, 2.2));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(1, 2, 1.5);
    scene.add(sun);

    // OpenStudio surfaces are one-sided sheets; draw both sides so a view from inside a courtyard or
    // under an overhang doesn't show holes. The glTF root node already turns OpenStudio's Z-up into Y-up.
    gltf.scene.traverse((obj) => {
      const mesh = obj as InstanceType<typeof THREE.Mesh>;
      if (mesh.isMesh) {
        for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
          m.side = THREE.DoubleSide;
        }
      }
    });
    scene.add(gltf.scene);

    const box = new THREE.Box3().setFromObject(gltf.scene);
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(box.getSize(new THREE.Vector3()).length() / 2, 1);
    const camera = new THREE.PerspectiveCamera(35, el.clientWidth / el.clientHeight, radius / 100, radius * 100);
    const fit = () => cameraDistance(radius, camera.fov, camera.aspect);
    camera.position.copy(center).add(new THREE.Vector3(1, 0.8, 1).normalize().multiplyScalar(fit()));

    const canvas = renderer.domElement;
    const controls = new OrbitControls(camera, canvas);
    controls.target.copy(center);
    const render = () => renderer.render(scene, camera);
    controls.addEventListener('change', render);
    controls.update();

    // Keyboard access: OrbitControls pans on arrow keys and orbits on Shift/Ctrl/Meta+arrows once it listens
    // to a focusable element; + and - zoom. The default orbit step (2*pi/height per press) is under a degree.
    canvas.tabIndex = 0;
    canvas.setAttribute('aria-label', '3D building model. Arrow keys pan, Shift+arrow keys orbit, plus and minus zoom.');
    controls.keyRotateSpeed = 10;
    controls.listenToKeyEvents(canvas);
    canvas.addEventListener('keydown', (event) => {
      if (event.key === '+' || event.key === '=') {
        controls.dollyOut(1.2); // dollyOut moves the camera closer
      } else if (event.key === '-' || event.key === '_') {
        controls.dollyIn(1.2);
      } else {
        return;
      }
      event.preventDefault();
      controls.update();
    });

    const resize = new ResizeObserver(() => {
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        // Keep the user's zoom relative to the fitted distance when the viewer's shape changes.
        const before = fit();
        camera.aspect = el.clientWidth / el.clientHeight;
        camera.position.sub(controls.target).multiplyScalar(fit() / before).add(controls.target);
        camera.updateProjectionMatrix();
        renderer.setSize(el.clientWidth, el.clientHeight);
        render();
      }
    });
    resize.observe(el);
    render();
    this.status.set('ready');

    this.disposeScene = () => {
      resize.disconnect();
      controls.dispose();
      gltf.scene.traverse((obj) => {
        const mesh = obj as InstanceType<typeof THREE.Mesh>;
        if (mesh.isMesh) {
          mesh.geometry.dispose();
          for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
            m.dispose();
          }
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
    };
  }
}

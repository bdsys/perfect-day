import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PhotoThumbnail } from "../PhotoThumbnail";
import { PRINT_WAIT_MS } from "../../lib/printing";
import { api } from "../../lib/api";

jest.mock("../../lib/api");
const get = api.photos.get as jest.Mock;

type Seen = { isIntersecting: boolean }[];
let observers: { cb: (e: Seen) => void; options?: { rootMargin?: string }; disconnect: jest.Mock }[];
const move = (near: boolean) =>
  act(async () => observers[observers.length - 1].cb([{ isIntersecting: near }]));

beforeEach(() => {
  observers = [];
  get.mockReset();
  jest.spyOn(URL, "createObjectURL").mockReset().mockReturnValue("blob:first");
  jest.spyOn(URL, "revokeObjectURL").mockReset().mockImplementation(() => {});
  global.IntersectionObserver = jest.fn((cb, options) => {
    const disconnect = jest.fn();
    observers.push({ cb, options, disconnect });
    return { observe: jest.fn(), disconnect };
  }) as unknown as typeof IntersectionObserver;
});

it("asks for its picture only once it is near the screen, then shows it and lets go on unmount", async () => {
  get.mockResolvedValue(new Blob([new Uint8Array([0xff, 0xd8, 0xff])], { type: "image/jpeg" }));
  const { unmount, container } = render(<PhotoThumbnail photoId="test-id" alt="test photo" className="thumbnail" />);
  expect(observers[0].options?.rootMargin).toBe("600px");
  await move(false);
  expect(get).not.toHaveBeenCalled();
  // The box holds the picture's place meanwhile.
  expect(container.querySelector('.thumbnail[aria-busy="true"]')).not.toBeNull();

  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "blob:first"));
  expect(get).toHaveBeenCalledWith("test-id", "thumb");
  expect(observers[0].disconnect).toHaveBeenCalled();

  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:first");
});

it("scrolled past before it arrives, it stays an empty box until it is near again", async () => {
  let arrive!: (b: Blob) => void;
  get.mockReturnValueOnce(new Promise<Blob>((r) => { arrive = r; })).mockResolvedValueOnce(new Blob(["a"]));
  render(<PhotoThumbnail photoId="a" alt="a" />);
  await move(true);
  await move(false);
  await act(async () => arrive(new Blob(["a"])));
  expect(screen.queryByRole("img")).toBeNull();
  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toBeInTheDocument());
});

it("row 61: switching photos shows the loading box, never the previous photo's revoked URL", async () => {
  get.mockResolvedValueOnce(new Blob(["a"])).mockReturnValueOnce(new Promise(() => {}));
  const { rerender, container } = render(<PhotoThumbnail photoId="a" alt="a" />);
  await move(true);
  await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "blob:first"));
  rerender(<PhotoThumbnail photoId="b" alt="b" />);
  expect(screen.queryByRole("img")).toBeNull();
  expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
});

describe("printing (row 143)", () => {
  const print = jest.fn();
  const pressP = (more: KeyboardEventInit = { ctrlKey: true }) =>
    act(async () => fireEvent.keyDown(window, { key: "p", cancelable: true, ...more }));
  const page = () => render(<>{["a", "b", "c"].map((id) => <PhotoThumbnail key={id} photoId={id} alt={id} />)}</>);

  // One that hangs keeps its turn (thumbTurns): let go of it after the test.
  let stuck: ((b: Blob) => void)[] = [];
  const never = () => new Promise<Blob>((r) => stuck.push(r));

  beforeEach(() => {
    print.mockReset();
    window.print = print;
    // jsdom draws nothing, so it never says a picture is drawn.
    jest.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    jest.useFakeTimers();
  });
  afterEach(async () => {
    await act(async () => stuck.forEach((r) => r(new Blob())));
    stuck = [];
    jest.useRealTimers();
  });

  it("Ctrl+P first loads the pictures further down, then prints", async () => {
    let last!: (b: Blob) => void;
    get.mockImplementation((id: string) => (id === "c" ? new Promise((r) => { last = r; }) : Promise.resolve(new Blob([id]))));
    page();
    expect(get).not.toHaveBeenCalled();
    expect(await pressP()).toBe(false); // the browser's own print, too early, is stopped
    expect(get).toHaveBeenCalledTimes(3);
    await act(() => jest.advanceTimersByTimeAsync(500));
    expect(print).not.toHaveBeenCalled();
    expect(await pressP()).toBe(false); // pressed again while waiting: still one print
    await act(async () => last(new Blob(["c"])));
    await act(() => jest.advanceTimersByTimeAsync(500));
    expect(print).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole("img")).toHaveLength(3);
  });

  it("a picture that never comes doesn't stop the print", async () => {
    get.mockImplementation(never);
    const { unmount } = page();
    await pressP({ metaKey: true });
    await act(() => jest.advanceTimersByTimeAsync(PRINT_WAIT_MS + 500));
    expect(print).toHaveBeenCalledTimes(1);
    unmount();
  });

  it("gone to another page before the pictures came: that one isn't printed", async () => {
    get.mockImplementation(never);
    const { unmount } = page();
    await pressP();
    unmount();
    await act(() => jest.advanceTimersByTimeAsync(PRINT_WAIT_MS + 500));
    expect(print).not.toHaveBeenCalled();

    page();
    await pressP();
    window.history.pushState(null, "", "/entries/e1");
    await act(() => jest.advanceTimersByTimeAsync(PRINT_WAIT_MS + 500));
    expect(print).not.toHaveBeenCalled();
    window.history.pushState(null, "", "/");
  });

  it("leaves the browser's own print alone when every picture is here, and other keys always", async () => {
    get.mockResolvedValue(new Blob(["a"]));
    page();
    expect(await pressP({})).toBe(true);
    expect(await pressP({ ctrlKey: true, shiftKey: true })).toBe(true);
    expect(get).not.toHaveBeenCalled();
    await pressP();
    await act(() => jest.advanceTimersByTimeAsync(500));
    expect(print).toHaveBeenCalledTimes(1);
    expect(await pressP()).toBe(true);
    expect(print).toHaveBeenCalledTimes(1);
  });

  it("printing from the browser's menu can't be held up, but it starts loading the rest", async () => {
    get.mockResolvedValue(new Blob(["a"]));
    page();
    await act(async () => void window.dispatchEvent(new Event("beforeprint")));
    expect(get).toHaveBeenCalledTimes(3);
  });
});
